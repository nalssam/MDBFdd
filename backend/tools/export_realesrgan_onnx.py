"""One-off: convert the official Real-ESRGAN anime 6B weights (.pth) to ONNX.

Not needed at runtime. Run in a throw-away environment:

    uv run --no-project --python 3.13 --with torch --with onnx --with onnxruntime --with numpy ^
        python backend/tools/export_realesrgan_onnx.py RealESRGAN_x4plus_anime_6B.pth ^
        backend/models/realesrgan_x4plus_anime_6b.onnx

Weights: https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.2.4/RealESRGAN_x4plus_anime_6B.pth
(BSD-3-Clause, Xintao Wang et al.). The architecture below is RRDBNet as in
basicsr/archs/rrdbnet_arch.py with num_block=6, num_feat=64, num_grow_ch=32, scale=4.
Input:  float32 NCHW RGB in [0, 1], any H and W.  Output: 4x larger, same layout.
"""

import sys

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F


class ResidualDenseBlock(nn.Module):
    def __init__(self, num_feat=64, num_grow_ch=32):
        super().__init__()
        self.conv1 = nn.Conv2d(num_feat, num_grow_ch, 3, 1, 1)
        self.conv2 = nn.Conv2d(num_feat + num_grow_ch, num_grow_ch, 3, 1, 1)
        self.conv3 = nn.Conv2d(num_feat + 2 * num_grow_ch, num_grow_ch, 3, 1, 1)
        self.conv4 = nn.Conv2d(num_feat + 3 * num_grow_ch, num_grow_ch, 3, 1, 1)
        self.conv5 = nn.Conv2d(num_feat + 4 * num_grow_ch, num_feat, 3, 1, 1)
        self.lrelu = nn.LeakyReLU(negative_slope=0.2)

    def forward(self, x):
        x1 = self.lrelu(self.conv1(x))
        x2 = self.lrelu(self.conv2(torch.cat((x, x1), 1)))
        x3 = self.lrelu(self.conv3(torch.cat((x, x1, x2), 1)))
        x4 = self.lrelu(self.conv4(torch.cat((x, x1, x2, x3), 1)))
        x5 = self.conv5(torch.cat((x, x1, x2, x3, x4), 1))
        return x5 * 0.2 + x


class RRDB(nn.Module):
    def __init__(self, num_feat, num_grow_ch=32):
        super().__init__()
        self.rdb1 = ResidualDenseBlock(num_feat, num_grow_ch)
        self.rdb2 = ResidualDenseBlock(num_feat, num_grow_ch)
        self.rdb3 = ResidualDenseBlock(num_feat, num_grow_ch)

    def forward(self, x):
        out = self.rdb3(self.rdb2(self.rdb1(x)))
        return out * 0.2 + x


class RRDBNet(nn.Module):
    def __init__(self, num_in_ch=3, num_out_ch=3, num_feat=64, num_block=6, num_grow_ch=32):
        super().__init__()
        self.conv_first = nn.Conv2d(num_in_ch, num_feat, 3, 1, 1)
        self.body = nn.Sequential(*[RRDB(num_feat, num_grow_ch) for _ in range(num_block)])
        self.conv_body = nn.Conv2d(num_feat, num_feat, 3, 1, 1)
        self.conv_up1 = nn.Conv2d(num_feat, num_feat, 3, 1, 1)
        self.conv_up2 = nn.Conv2d(num_feat, num_feat, 3, 1, 1)
        self.conv_hr = nn.Conv2d(num_feat, num_feat, 3, 1, 1)
        self.conv_last = nn.Conv2d(num_feat, num_out_ch, 3, 1, 1)
        self.lrelu = nn.LeakyReLU(negative_slope=0.2)

    def forward(self, x):
        feat = self.conv_first(x)
        feat = feat + self.conv_body(self.body(feat))
        feat = self.lrelu(self.conv_up1(F.interpolate(feat, scale_factor=2, mode="nearest")))
        feat = self.lrelu(self.conv_up2(F.interpolate(feat, scale_factor=2, mode="nearest")))
        return self.conv_last(self.lrelu(self.conv_hr(feat)))


def main(pth: str, out: str) -> None:
    state = torch.load(pth, map_location="cpu", weights_only=True)
    state = state.get("params_ema") or state.get("params") or state
    net = RRDBNet()
    net.load_state_dict(state, strict=True)
    net.eval()

    dummy = torch.rand(1, 3, 64, 80)
    kwargs = dict(
        input_names=["input"], output_names=["output"], opset_version=17,
        dynamic_axes={"input": {0: "n", 2: "h", 3: "w"}, "output": {0: "n", 2: "h4", 3: "w4"}},
    )
    try:
        torch.onnx.export(net, dummy, out, dynamo=False, **kwargs)   # classic exporter
    except TypeError:
        torch.onnx.export(net, dummy, out, **kwargs)

    # Validate: ONNX Runtime must reproduce PyTorch on sizes it was not traced with.
    import onnx
    import onnxruntime as ort

    onnx.checker.check_model(onnx.load(out))
    sess = ort.InferenceSession(out, providers=["CPUExecutionProvider"])
    worst = 0.0
    for h, w in [(64, 80), (37, 123), (200, 96)]:
        x = torch.rand(1, 3, h, w)
        with torch.no_grad():
            ref = net(x).numpy()
        got = sess.run(None, {"input": x.numpy()})[0]
        assert got.shape == (1, 3, h * 4, w * 4), got.shape
        worst = max(worst, float(np.abs(ref - got).max()))
    print(f"exported {out}; max |torch - onnxruntime| = {worst:.2e}")
    assert worst < 1e-3


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])

# 함께 쓰는 라이브러리와 모델

라이선스는 각 프로젝트가 밝힌 대로 적었습니다. 정확한 조건은 각 프로젝트의 라이선스 문서를 확인하세요.
"묶음에 포함"은 배포 압축 파일 안에 들어 있다는 뜻이고, "설치할 때 받음"은 설치 스크립트가
각 공식 배포처에서 사용자 PC로 직접 내려받는다는 뜻입니다.
**오프라인 설치 파일**(`mdbf-ttukttak-<버전>-offline.zip`, 한글 이름 `몽당분필뚝딱-<버전>-오프라인.zip`)은
"설치할 때 받음"에 적힌 것까지 모두 `offline` 폴더에 담아 함께 나눠 줍니다(맨 아래 표).

## 묶음에 포함

| 이름 | 쓰임 | 라이선스 | 출처 |
|---|---|---|---|
| qrcode-generator 2.0.4 | QR 코드 만들기 (`app/vendor/qrcode.mjs`) | MIT | https://github.com/kazuhikoarase/qrcode-generator |
| YuNet 2023mar | 얼굴 찾기 모델 (`backend/models/face_detection_yunet_2023mar.onnx`, 라이선스 글 `YuNet.LICENSE.txt` 함께 포함) | MIT | https://github.com/opencv/opencv_zoo |
| Real-ESRGAN x4plus anime 6B | 4배 키우기 모델, 공식 가중치를 ONNX로 변환 (`backend/models/realesrgan_x4plus_anime_6b.onnx`, 라이선스 글 `Real-ESRGAN.LICENSE.txt` 함께 포함) | BSD-3-Clause | https://github.com/xinntao/Real-ESRGAN |
| informative-drawings contour style (Caroline Chan) | 컬러링 도안·협동화의 선 그림 모델, 공식 가중치를 ONNX로 변환 (`backend/models/informative_contour.onnx`, 라이선스 글 `informative-drawings.LICENSE.txt` 함께 포함) | MIT | https://github.com/carolineec/informative-drawings |
| Python 3.13 (Windows embeddable package, 64-bit) | 처리 엔진 실행. python.org의 공식 압축 파일 그대로 (`bundled/python-3.13.x-embed-amd64.zip`, 0.3.2부터. 라이선스 글은 그 압축 파일 안의 `LICENSE.txt`) | PSF License | https://www.python.org |

## 설치할 때 받음

| 이름 | 쓰임 | 라이선스 | 출처 |
|---|---|---|---|
| Electron 45 | 화면 엔진 | MIT (Chromium 등 포함 구성 요소는 각자의 라이선스) | https://github.com/electron/electron |
| uv | 파이썬 설치 도구 | Apache-2.0 / MIT | https://github.com/astral-sh/uv |
| ONNX Runtime | 모델 실행 | MIT | https://github.com/microsoft/onnxruntime |
| NumPy | 배열 계산 | BSD-3-Clause (함께 들어 있는 구성 요소는 각자의 라이선스) | https://numpy.org |
| Pillow | 이미지 읽기·쓰기 | MIT-CMU (HPND) | https://python-pillow.org |
| pillow-heif | HEIC 사진 읽기 | BSD-3-Clause (함께 들어 있는 코덱은 각자의 라이선스) | https://github.com/bigcat88/pillow_heif |
| OpenCV (opencv-python-headless) | 얼굴 찾기, 블러 | Apache-2.0 (함께 들어 있는 구성 요소는 각자의 라이선스) | https://opencv.org |
| **PyMuPDF** | PDF 압축·합치기·이미지 변환 | **AGPL-3.0** (또는 Artifex 상용 라이선스) | https://github.com/pymupdf/PyMuPDF |
| pywin32 | 한글·MS 오피스 자동화 | PSF License | https://github.com/mhammond/pywin32 |
| psutil | 프로세스·메모리 확인 | BSD-3-Clause | https://github.com/giampaolo/psutil |
| BiRefNet general lite (ONNX) | 배경 지우기 모델 | MIT | https://github.com/ZhengPeng7/BiRefNet , 배포: https://github.com/danielgatis/rembg |
| IS-Net general use (ONNX) | 배경 지우기 모델(가벼운 대체), 컬러링 도안·협동화에서 주인공과 배경 가르기(처음 쓸 때 받음) | Apache-2.0 | https://github.com/xuebinqin/DIS , 배포: https://github.com/danielgatis/rembg |

위 라이브러리가 함께 끌어오는 것(`backend/requirements.lock`에 판과 검증값이 적혀 있습니다. 라이선스는 각 배포 파일에 적힌 대로):

| 이름 | 끌어오는 쪽 | 라이선스 | 출처 |
|---|---|---|---|
| flatbuffers | ONNX Runtime | Apache-2.0 | https://github.com/google/flatbuffers |
| protobuf | ONNX Runtime | BSD-3-Clause | https://github.com/protocolbuffers/protobuf |
| packaging | ONNX Runtime | Apache-2.0 또는 BSD-2-Clause | https://github.com/pypa/packaging |
| networkx | PyMuPDF | BSD-3-Clause | https://networkx.org |
| PyYAML | PyMuPDF | MIT | https://pyyaml.org |
| tabulate | PyMuPDF | MIT | https://github.com/astanin/python-tabulate |
| pymupdf4llm, pymupdf-layout | PyMuPDF 2.x가 요구하는 빈 패키지(코드는 PyMuPDF 안에 있음. 배포 파일에 라이선스 표기가 따로 없음) | PyMuPDF와 같은 배포자 | https://github.com/pymupdf |

BiRefNet과 IS-Net의 라이선스 글은 `backend/models/BiRefNet.LICENSE.txt`, `backend/models/IS-Net.LICENSE.txt`로 묶음에 들어 있습니다.

## 오프라인 설치 파일에 함께 들어 있는 것

오프라인 설치 파일은 보통 묶음에 `offline` 폴더를 더한 것입니다. 설치 스크립트는 이 폴더가 있으면 인터넷에서 받지 않고
여기 있는 파일을 씁니다(검증값은 똑같이 확인합니다). 모두 각 공식 배포처의 파일 그대로이고, 고치지 않았습니다.

| `offline` 안의 파일 | 무엇 | 라이선스 글이 있는 곳 |
|---|---|---|
| `electron-v45.x-win32-x64.zip` | Electron (github.com/electron 의 배포 파일) | 그 압축 파일 안의 `LICENSE`, `LICENSES.chromium.html` |
| `uv-<판>-x86_64-pc-windows-msvc.zip` | uv (github.com/astral-sh/uv 의 배포 파일) | `offline/licenses/uv.LICENSE-APACHE.txt`, `uv.LICENSE-MIT.txt` |
| `wheels/*.whl` | 위 두 표의 파이썬 라이브러리 16개 (PyPI의 Python 3.13·64비트 윈도우용 파일) | 각 파일 안의 `*.dist-info` (라이선스 표기가 없는 것은 위 표 참고) |
| `models/birefnet-general-lite.onnx` | BiRefNet general lite (github.com/danielgatis/rembg 의 배포 파일) | `offline/models/BiRefNet.LICENSE.txt` |
| `models/isnet-general-use.onnx` | IS-Net general use (github.com/danielgatis/rembg 의 배포 파일) | `offline/models/IS-Net.LICENSE.txt` |

PyMuPDF는 AGPL-3.0입니다. 이 프로그램 전체를 AGPL-3.0으로 배포하는 까닭이며(`LICENSE.md`), 소스는 묶음의 `program` 폴더에 그대로 들어 있습니다.

## 쓰는 서비스

| 이름 | 쓰임 | 보내는 것 |
|---|---|---|
| is.gd (안 되면 v.gd, tinyurl.com) | 단축주소 만들기 | 줄이려는 주소만 |

한컴오피스 한글과 Microsoft Office는 사용자의 PC에 설치된 것을 그대로 불러 씁니다(이 프로그램에 포함되지 않습니다).

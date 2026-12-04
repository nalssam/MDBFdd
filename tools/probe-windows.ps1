# Dev / support helper: what Windows itself says about the app's windows. Read-only: it never
# moves the mouse, sends no input and changes nothing.
#
#   powershell -ExecutionPolicy Bypass -File tools\probe-windows.ps1 -ProcessId <main electron pid> [-Points "x,y;x,y;..."] [-All]
#
# For every visible top-level window of that process (in z-order, #1 = on top):
#   title / class, rect (screen px), extended style bits (TOPMOST, NOACTIVATE, TRANSPARENT, LAYERED),
#   oleDropTarget = registered with Windows as a place files can be dropped on,
#   region = bounding box of the window region (setShape), relative to the window; "none" = whole rectangle
# For every point of -Points (screen px): which top-level window a click or a dragged file
# at that pixel would be given to (WindowFromPoint), and whether it is one of ours.
# -All also lists the process's hidden windows.
param(
  [Parameter(Mandatory = $true)][int]$ProcessId,
  [string]$Points = '',
  [switch]$All
)
$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

Add-Type @'
using System;
using System.Text;
using System.Collections.Generic;
using System.Runtime.InteropServices;
public static class MdbfProbe {
  public delegate bool EnumProc(IntPtr h, IntPtr l);
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
  [StructLayout(LayoutKind.Sequential)] public struct POINT { public int X, Y; }
  [DllImport("user32.dll")] static extern bool EnumWindows(EnumProc f, IntPtr l);
  [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetClassName(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern IntPtr GetProp(IntPtr h, string name);
  [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll", EntryPoint = "GetWindowLongPtrW")] static extern IntPtr GetWindowLongPtr(IntPtr h, int i);
  [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] static extern int GetWindowRgnBox(IntPtr h, out RECT r);
  [DllImport("user32.dll")] static extern IntPtr WindowFromPoint(POINT p);
  [DllImport("user32.dll")] static extern IntPtr GetAncestor(IntPtr h, uint flags);
  [DllImport("user32.dll")] static extern IntPtr SetThreadDpiAwarenessContext(IntPtr ctx);

  static string Text(IntPtr h) { var sb = new StringBuilder(256); GetWindowText(h, sb, 256); return sb.ToString(); }
  static string Class(IntPtr h) { var sb = new StringBuilder(256); GetClassName(h, sb, 256); return sb.ToString(); }

  public static List<string> Scan(uint pid, string points, bool all) {
    // real pixels on every monitor, whatever its scale (this thread only)
    try { SetThreadDpiAwarenessContext(new IntPtr(-4)); } catch (Exception) { }
    var o = new List<string>();
    var ours = new List<IntPtr>();
    var rank = new Dictionary<IntPtr, int>();
    EnumWindows((h, l) => {                       // top-level windows, topmost first
      uint p; GetWindowThreadProcessId(h, out p);
      if (p != pid) return true;
      bool vis = IsWindowVisible(h);
      if (!vis && !all) return true;
      if (vis) { ours.Add(h); rank[h] = ours.Count; }
      RECT r; GetWindowRect(h, out r);
      RECT g; int kind = GetWindowRgnBox(h, out g);
      long ex = GetWindowLongPtr(h, -20).ToInt64();
      var bits = new List<string>();
      if ((ex & 0x8) != 0) bits.Add("TOPMOST");
      if ((ex & 0x08000000) != 0) bits.Add("NOACTIVATE");
      if ((ex & 0x20) != 0) bits.Add("TRANSPARENT");
      if ((ex & 0x80000) != 0) bits.Add("LAYERED");
      if ((ex & 0x80) != 0) bits.Add("TOOLWINDOW");
      o.Add(String.Format("{0} hwnd=0x{1:X} title='{2}' class={3} rect={4},{5} {6}x{7} ex={8} oleDropTarget={9} region={10}",
        vis ? "#" + rank[h] : "(hidden)", h.ToInt64(), Text(h), Class(h), r.L, r.T, r.R - r.L, r.B - r.T,
        bits.Count > 0 ? String.Join("|", bits.ToArray()) : "-",
        GetProp(h, "OleDropTargetInterface") != IntPtr.Zero,
        kind == 0 ? "none" : String.Format("{0},{1} {2}x{3}{4}", g.L, g.T, g.R - g.L, g.B - g.T, kind == 3 ? " (several rects)" : "")));
      return true;
    }, IntPtr.Zero);
    if (ours.Count == 0) o.Add("no visible top-level window belongs to process " + pid);
    foreach (var part in (points ?? "").Split(new[] { ';' }, StringSplitOptions.RemoveEmptyEntries)) {
      var xy = part.Split(',');
      int x, y;
      if (xy.Length != 2 || !int.TryParse(xy[0].Trim(), out x) || !int.TryParse(xy[1].Trim(), out y)) { o.Add("point " + part + " -> not understood"); continue; }
      POINT pt; pt.X = x; pt.Y = y;
      IntPtr hit = WindowFromPoint(pt);
      IntPtr root = hit == IntPtr.Zero ? IntPtr.Zero : GetAncestor(hit, 2);
      if (root == IntPtr.Zero) root = hit;
      uint hp = 0; if (root != IntPtr.Zero) GetWindowThreadProcessId(root, out hp);
      o.Add(String.Format("point {0},{1} -> {2}hwnd=0x{3:X} title='{4}' class={5} pid={6}",
        x, y, rank.ContainsKey(root) ? "OURS #" + rank[root] + " " : (hp == pid ? "OURS " : "other "), root.ToInt64(), hp == pid ? Text(root) : "(not ours)", Class(root), hp));
    }
    return o;
  }
}
'@

[MdbfProbe]::Scan([uint32]$ProcessId, $Points, [bool]$All)

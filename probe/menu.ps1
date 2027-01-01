param([string]$Folder,[int]$Count,[switch]$Invoke)
Add-Type -TypeDefinition @'
using System; using System.Collections.Generic; using System.Runtime.InteropServices; using System.Text;
[ComImport, Guid("000214E6-0000-0000-C000-000000000046"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface ISF { void a(); void b(); void c(); void d(); void e(); void f(); void g();
 [PreserveSig] int GetUIObjectOf(IntPtr h, uint n, [MarshalAs(UnmanagedType.LPArray)] IntPtr[] p, ref Guid iid, IntPtr r, [MarshalAs(UnmanagedType.IUnknown)] out object o); }
[ComImport, Guid("000214e4-0000-0000-c000-000000000046"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface ICM { [PreserveSig] int Query(IntPtr m, uint i, uint a, uint z, uint f); [PreserveSig] int Invoke(ref CMI c); [PreserveSig] int Str(UIntPtr id, uint t, IntPtr r, [MarshalAs(UnmanagedType.LPWStr)] StringBuilder s, uint n); }
[StructLayout(LayoutKind.Sequential)] public struct CMI { public int cb; public int mask; public IntPtr h; public IntPtr verb; public IntPtr par; public IntPtr dir; public int show; public int hk; public IntPtr ic; }
public static class P {
 [DllImport("shell32", CharSet=CharSet.Unicode)] static extern int SHParseDisplayName(string n, IntPtr b, out IntPtr p, uint i, out uint o);
 [DllImport("shell32")] static extern int SHBindToParent(IntPtr p, ref Guid iid, [MarshalAs(UnmanagedType.IUnknown)] out object o, out IntPtr last);
 [DllImport("user32")] static extern IntPtr CreatePopupMenu(); [DllImport("user32")] static extern int GetMenuItemCount(IntPtr m);
 [DllImport("user32")] static extern uint GetMenuItemID(IntPtr m, int p); [DllImport("user32")] static extern uint GetMenuDefaultItem(IntPtr m, uint a, uint b);
 [DllImport("user32", CharSet=CharSet.Unicode)] static extern int GetMenuString(IntPtr m, uint i, StringBuilder s, int n, uint f);
 public static string Run(string[] files, bool invoke) {
  Guid sf=new Guid("000214E6-0000-0000-C000-000000000046"), cm=new Guid("000214e4-0000-0000-c000-000000000046"); object o=null; var l=new List<IntPtr>();
  foreach (var f in files) { IntPtr p,c; uint x; Marshal.ThrowExceptionForHR(SHParseDisplayName(f,IntPtr.Zero,out p,0,out x)); Marshal.ThrowExceptionForHR(SHBindToParent(p,ref sf,out o,out c)); l.Add(c); }
  object u; Marshal.ThrowExceptionForHR(((ISF)o).GetUIObjectOf(IntPtr.Zero,(uint)l.Count,l.ToArray(),ref cm,IntPtr.Zero,out u));
  var m=CreatePopupMenu(); var c2=(ICM)u; Marshal.ThrowExceptionForHR(c2.Query(m,0,1,0x7fff,0)); uint def=GetMenuDefaultItem(m,0,0); var r=new StringBuilder("default="); int verb=-1; var names=new List<string>(); string dn="none";
  for (int i=0;i<GetMenuItemCount(m);i++) { uint id=GetMenuItemID(m,i); if (id==0||id==0xffffffff) continue; var s=new StringBuilder(200); GetMenuString(m,(uint)i,s,200,0x400); names.Add(s.ToString()); if (id==def) { dn=s.ToString(); verb=(int)id-1; } }
  r.Append(dn+" | "+string.Join(", ",names));
  if (invoke && verb>=0) { var ci=new CMI(); ci.cb=Marshal.SizeOf(ci); ci.verb=(IntPtr)verb; ci.show=1; r.Append(" | invoke hr="+c2.Invoke(ref ci).ToString("x")); }
  return r.ToString(); } }
'@
$f = Get-ChildItem $Folder -File | Sort-Object Name | Select-Object -First $Count -ExpandProperty FullName
"$Count files: " + [P]::Run([string[]]$f, [bool]$Invoke)
if ($Invoke) { Start-Sleep 2 }

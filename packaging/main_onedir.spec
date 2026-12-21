# -*- mode: python ; coding: utf-8 -*-
"""easyTA v3 final folder build (PyInstaller onedir, B6).

B6 删除 Tk 层后本 spec 只服务 PySide6 Qt 应用（默认入口 Qt；--tk 已移除）。
原包体积目标 ≤120 MB，动力学拟合版本增加 SciPy 及其运行库：

* **Qt 裁剪**：排除未使用的 Qt Python 扩展（Qml/Quick/Designer/WebEngine/
  3D/Multimedia/Charts 等）——PyInstaller 的 Qt hook 只为实际收集的 Qt 模块
  带入 DLL/插件/翻译；Analysis 之后再做一次兜底过滤，删掉 translations、
  无关插件目录与 opengl32sw.dll（Qt 软件 OpenGL，约 20 MB，本应用不需要）。
* **插件白名单**：只保留 Qt Widgets 应用必需的 qwindows/qoffscreen 平台插件、
  Windows 样式插件与 ico/jpeg/gif 图片格式插件。
* **matplotlib**：只保留 Agg 后端（B4 导出与 B3 预览都用 Agg）；TkAgg 随
  Tk 层删除不再收集。
* **删除 Tcl/Tk**：ui/ 删除后 tkinter 不再进入 import 图；excludes 再显式
  排除 tkinter/_tkinter/PIL.ImageTk 兜底，包内不再有 _tcl_data/_tk_data/
  tcl8/tcl86t/tk86t（B5 包约 7.5 MB）。
* **PIL 插件裁剪**：matplotlib 只依赖 PIL.Image 与 _imaging；本应用不用 PIL
  解码图片，故删掉未用的 PIL 图像插件（_avif 约 7.5 MB、_webp、_imagingcms、
  _imagingmath、_imagingtk）。
* **PyOpenGL**：pyqtgraph 走 CPU 路径，不启用 OpenGL，因此显式排除
  （如需 GPU 路径：把 excludes 里的 "OpenGL" 去掉，并加
  collect_submodules("OpenGL") 到 hiddenimports）。
* **originpro / OriginExt**：保持 A 轨 hiddenimports，另补 pywin32 动态导入。
* **v3.3.9 Origin 导出进程隔离**：GUI 不再在进程内调用 Origin COM；导出时用
  同一 exe + `TA_ORIGIN_HELPER=1` 启动 helper 子进程（模块
  `ui_qt/origin_helper.py` / `ui_qt/origin_export.py`，已加入 hiddenimports）。
* onedir，不启用 UPX（Qt DLL 压缩风险高）。
"""
import glob
import os
from importlib.metadata import distribution
from pathlib import Path
from runpy import run_path

project_root = Path(SPECPATH).parent
src = project_root / "src"
app_name = run_path(str(src / "ta_analyzer" / "__init__.py"))["APP_NAME"]
icon = src / "ta_analyzer" / "assets" / "ta_icon.ico"
scipy_dist = distribution("scipy")
scipy_license = scipy_dist.locate_file(f"scipy-{scipy_dist.version}.dist-info/LICENSE.txt")

# A 轨既有：清理 site-packages 里 mypyc 生成的多余 .pyd。
stray_extensions = []
for entry in glob.glob(os.path.join(str(src.parent / ".venv" / "Lib" / "site-packages"),
                                    "*__mypyc*.pyd")):
    stray_extensions.append(os.path.basename(entry).split(".")[0])

# 未使用的 Qt 模块：排除 Python 扩展 -> hook 不再收集对应 DLL/插件/翻译。
QT_EXCLUDES = [
    "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuickControls2",
    "PySide6.QtQuickWidgets", "PySide6.QtQuickTest",
    "PySide6.QtDesigner", "PySide6.QtDesignerComponents",
    "PySide6.QtHelp", "PySide6.QtUiTools",
    "PySide6.QtSql", "PySide6.QtTest", "PySide6.QtDBus",
    "PySide6.QtOpenGL", "PySide6.QtOpenGLWidgets",
    "PySide6.QtSvg", "PySide6.QtSvgWidgets",
    "PySide6.QtPrintSupport", "PySide6.QtNetwork",
    "PySide6.QtConcurrent", "PySide6.QtXml",
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick", "PySide6.QtWebChannel",
    "PySide6.QtWebSockets", "PySide6.QtHttpServer", "PySide6.QtNetworkAuth",
    "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets",
    "PySide6.QtPositioning", "PySide6.QtLocation",
    "PySide6.QtBluetooth", "PySide6.QtNfc", "PySide6.QtSerialPort",
    "PySide6.QtSerialBus", "PySide6.QtSensors", "PySide6.QtSpatialAudio",
    "PySide6.QtTextToSpeech", "PySide6.QtRemoteObjects",
    "PySide6.QtStateMachine", "PySide6.QtScxml",
    "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtGraphs",
    "PySide6.QtGraphsWidgets", "PySide6.QtPdf", "PySide6.QtPdfWidgets",
    "PySide6.Qt3DCore", "PySide6.Qt3DRender", "PySide6.Qt3DInput",
    "PySide6.Qt3DLogic", "PySide6.Qt3DAnimation", "PySide6.Qt3DExtras",
    "PySide6.QtAxContainer",
]

excludes = stray_extensions + [
    "pandas",           # A 轨既有：Origin 导出降级路径不需要 pandas
    "PyQt5", "PyQt6",   # 只允许 PySide6
    "OpenGL",           # CPU 路径不启用 pyqtgraph.opengl（见模块 docstring）
    # B6：Tk 层已删除；显式排除兜底，确保 Tcl/Tk 数据不会进包。
    "tkinter", "_tkinter", "matplotlib.backends.backend_tkagg",
    "PIL.ImageTk",
] + QT_EXCLUDES

# pyqtgraph 0.13.7 的 __init__ 已静态导入本应用用到的全部子模块
# （graphicsItems/widgets/imageview/colormap/functions）；canvas/parametertree/
# flowchart/opengl/exporters 属可选子系统，不随主入口加载，无需 hiddenimports。
hiddenimports = [
    "originpro", "OriginExt",
    "win32com", "win32com.client", "pythoncom", "pywintypes",
    "matplotlib.backends.backend_agg",
    # v3.2.4 启动优化：启动画面（main.py 延迟导入）与冻结色标 LUT
    "ta_analyzer.ui_qt.splash",
    "ta_analyzer.ui_qt._colormap_luts",
    # v3.3.9 Origin 导出进程隔离：helper 入口只在环境变量分支 import，
    # 显式登记，避免打包后子进程（同一 exe + TA_ORIGIN_HELPER=1）缺模块。
    "ta_analyzer.ui_qt.origin_helper",
    "ta_analyzer.ui_qt.origin_export",
    # v3.4.1 右下角相减对话框：app 内延迟 import 子模块，显式登记兜底，
    # 避免打包后点按钮时才暴露缺模块。
    "ta_analyzer.ui_qt.dialogs.difference",
    "ta_analyzer.ui_qt.scaled_difference",
    # Topic 7.3：特征峰动态位移与展宽追踪
    "ta_analyzer.core.peak_tracking",
    "ta_analyzer.ui_qt.dialogs.peak_tracking",
    "ta_analyzer.ui_qt.dialogs.onboarding_layout",
    "ta_analyzer.ui_qt.dialogs.onboarding_overlay",
    "ta_analyzer.ui_qt.dialogs.quick_help",
    # Agent workflow integration: local bridge, ctl CLI, headless batch CLI, MCP stdio server
    "ta_analyzer.core.analysis_runner",
    "ta_analyzer.core.ops.crop",
    "ta_analyzer.core.workflow_export",
    "ta_analyzer.ui_qt.dialogs.crop",
    "ta_analyzer.bridge",
    "ta_analyzer.bridge.server",
    "ta_analyzer.bridge.client",
    "ta_analyzer.bridge.handlers",
    "ta_analyzer.ctl",
    "ta_analyzer.batch_cli",
    "ta_analyzer.core.review_snapshot",
    "ta_analyzer.mcp_server",
]

a = Analysis(
    [str(project_root / "packaging" / "entry.py")],
    pathex=[str(src)],
    binaries=[],
    # Preserve the license notices shipped with the SciPy wheel and its DLLs.
    datas=[(str(icon), "assets"), (str(scipy_license), "licenses/scipy")],
    hiddenimports=hiddenimports,
    hookspath=[],
    # B4 导出渲染器 / B3 对话框预览都用 Agg（Tk 层已删，无 TkAgg 需求）。
    hooksconfig={"matplotlib": {"backends": ["Agg"]}},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)

# --------------------------------------------------------------------------- #
# Qt 产物兜底裁剪（Analysis 之后，COLLECT 之前）
# --------------------------------------------------------------------------- #
KEEP_PLUGIN_FILES = {
    "platforms/qwindows.dll",
    "platforms/qoffscreen.dll",
    "styles/qwindowsvistastyle.dll",
    "styles/qmodernwindowsstyle.dll",
    "imageformats/qico.dll",
    "imageformats/qjpeg.dll",
    "imageformats/qgif.dll",
}

# 收集到的未使用 Qt DLL（即使作为二进制依赖被带入也删掉；保留的插件不依赖它们）。
DROP_DLL_PREFIXES = (
    "Qt6Qml", "Qt6Quick", "Qt6Designer", "Qt6Help", "Qt6UiTools",
    "Qt6Sql", "Qt6Test", "Qt6Svg", "Qt6OpenGL", "Qt6Pdf",
    "Qt6WebEngine", "Qt6Multimedia", "Qt6Positioning", "Qt6Location",
    "Qt6Bluetooth", "Qt6Nfc", "Qt6SerialPort", "Qt6SerialBus",
    "Qt6Sensors", "Qt6SpatialAudio", "Qt6TextToSpeech", "Qt6RemoteObjects",
    "Qt6StateMachine", "Qt6Scxml", "Qt6Charts", "Qt6DataVisualization",
    "Qt6Graphs", "Qt63D", "Qt6AxContainer", "Qt6Qml",
)
DROP_BINARY_NAMES = {
    "opengl32sw.dll",
    "pyside6qml.abi3.dll",
}

# B6：本应用不使用 PIL 解码图片；matplotlib 只需要 PIL.Image + _imaging。
# PyInstaller 的 PIL hook 会把全部图像插件收进来（_avif 约 7.5 MB），这里删掉未用项。
DROP_PIL_BINARY_PREFIXES = (
    "_avif", "_webp", "_imagingcms", "_imagingmath", "_imagingtk",
)


def _relative_dest(dest):
    return dest.replace("\\", "/")


def _keep_output(dest):
    """True = 保留该产物（Qt 白名单 / 去翻译 / 去未用 Qt DLL 与 PIL 插件）。"""
    rel = _relative_dest(dest)
    filename = rel.rsplit("/", 1)[-1]
    if "/translations/" in rel:
        return False
    if "/plugins/" in rel:
        plugin = rel.split("/plugins/", 1)[1]
        return plugin in KEEP_PLUGIN_FILES
    if rel.startswith("PIL/"):
        for prefix in DROP_PIL_BINARY_PREFIXES:
            if filename.startswith(prefix):
                return False
    if filename in DROP_BINARY_NAMES:
        return False
    for prefix in DROP_DLL_PREFIXES:
        if filename.startswith(prefix):
            return False
    return True


a.binaries = [entry for entry in a.binaries if _keep_output(entry[0])]
a.datas = [entry for entry in a.datas if _keep_output(entry[0])]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=app_name,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,              # 不压缩 Qt DLL（B5 决策：避免 Qt DLL 被 UPX 破坏）
    console=False,          # GUI 程序；headless 模式由 _enable_cli_output 接管输出
    disable_windowed_traceback=False,
    icon=str(icon),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name=app_name,
)

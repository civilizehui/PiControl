"""Pi Control's standalone window, backed by the bundled Qt WebEngine."""
from pathlib import Path
import sys

try:
    from PySide6.QtCore import QLockFile, QUrl, Qt
    from PySide6.QtGui import QIcon
    from PySide6.QtWebEngineCore import QWebEngineProfile, QWebEngineSettings
    from PySide6.QtWebEngineWidgets import QWebEngineView
    from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox
except ImportError as exc:
    raise RuntimeError('缺少桌面窗口组件，请安装 requirements.txt 中的依赖') from exc

from .paths import ROOT


def open_window(url, data_directory, packaged=False):
    if sys.platform.startswith('linux'):
        import os
        if not any(os.environ.get(key) for key in ('DISPLAY', 'WAYLAND_DISPLAY', 'QT_QPA_PLATFORM')):
            raise RuntimeError('当前会话没有桌面显示环境。可用 --no-window 仅启动本机服务。')

    app = QApplication([sys.argv[0]])
    app.setApplicationName('Pi Control')
    app.setDesktopFileName('pi-control' if packaged else 'pi-control-source')
    app.setWindowIcon(QIcon(str(ROOT / 'web' / 'favicon.svg')))
    window_lock = QLockFile(str(data_directory / 'desktop-window.lock'))
    window_lock.setStaleLockTime(0)
    if not window_lock.tryLock(0):
        if window_lock.error() == QLockFile.LockError.LockFailedError:
            QMessageBox.information(None, 'Pi Control', '这个数据目录已打开 Pi Control 窗口。')
            return 0
        raise RuntimeError('无法访问 Pi Control 桌面数据目录')
    profile = QWebEngineProfile('PiControl', app)
    profile.setPersistentStoragePath(str(data_directory / 'desktop' / 'profile'))
    profile.setCachePath(str(data_directory / 'desktop' / 'cache'))
    children = []

    def save_download(download):
        default_folder = download.downloadDirectory() or str(Path.home())
        proposed = str(Path(default_folder) / download.suggestedFileName())
        filename, _ = QFileDialog.getSaveFileName(app.activeWindow(), '保存下载文件', proposed)
        if filename:
            target = Path(filename)
            download.setDownloadDirectory(str(target.parent))
            download.setDownloadFileName(target.name)
            download.accept()

    profile.downloadRequested.connect(save_download)

    def make_window(primary=False):
        window = QWebEngineView(profile)
        window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        window.setWindowTitle('Pi Control')
        window.resize(1360 if primary else 1100, 880 if primary else 780)
        if not primary:
            children.append(window)
            window.destroyed.connect(lambda: children.remove(window))
            window.titleChanged.connect(window.setWindowTitle)
        page = window.page()
        page.settings().setAttribute(QWebEngineSettings.WebAttribute.FullScreenSupportEnabled, True)

        def fullscreen(request):
            request.accept()
            if request.toggleOn():
                window.showFullScreen()
            else:
                window.showNormal()

        def new_window(request):
            child = make_window()
            request.openIn(child.page())
            child.show()

        page.fullScreenRequested.connect(fullscreen)
        page.newWindowRequested.connect(new_window)
        page.windowCloseRequested.connect(window.close)
        return window

    window = make_window(primary=True)
    window.destroyed.connect(app.quit)
    window.load(QUrl(url))
    window.show()
    return app.exec()

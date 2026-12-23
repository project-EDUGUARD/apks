import ctypes
import os
import shutil
import subprocess
import sys
import winreg

from PyQt5.QtCore import Qt, QThread, pyqtSignal
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QApplication,
    QCheckBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

APP_NAME = "EDUGUARD Admin"
PUBLISHER = "EDUGUARD"
APP_VERSION = "1.0.0"
SHORTCUT_NAME = "EDUGUARD"
ARCHIVE_NAME = "EDUGUARD-Admin.7z"
DEFAULT_INSTALL_DIR = r"C:\Program Files\EDUGUARD"
UNINSTALL_REG_KEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\EDUGUARD_Admin"


def resource_path(filename: str) -> str:
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    candidate = os.path.join(base, filename)
    if os.path.exists(candidate):
        return candidate
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), filename)


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def elevate_if_needed() -> None:
    if sys.platform == "win32" and not is_admin():
        params = " ".join(f'"{arg}"' for arg in sys.argv)
        ctypes.windll.shell32.ShellExecuteW(
            None, "runas", sys.executable, params, None, 1
        )
        sys.exit(0)


def find_7z_executable() -> str | None:
    candidates = [
        resource_path("7z.exe"),
        resource_path("7za.exe"),
        r"C:\Program Files\7-Zip\7z.exe",
        r"C:\Program Files (x86)\7-Zip\7z.exe",
        shutil.which("7z"),
        shutil.which("7za"),
    ]
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return None


def find_main_exe(root_dir: str) -> str | None:
    direct = os.path.join(root_dir, "main.exe")
    if os.path.isfile(direct):
        return direct
    for dirpath, _, filenames in os.walk(root_dir):
        if "main.exe" in filenames:
            return os.path.join(dirpath, "main.exe")
    return None


def create_desktop_shortcut(target_exe: str, shortcut_name: str, working_dir: str) -> str:
    desktop = os.path.join(os.environ.get("PUBLIC", r"C:\Users\Public"), "Desktop")
    if not os.path.isdir(desktop):
        desktop = os.path.join(os.path.expanduser("~"), "Desktop")
    lnk_path = os.path.join(desktop, f"{shortcut_name}.lnk")

    ps_script = (
        f'$ws = New-Object -ComObject WScript.Shell; '
        f'$sc = $ws.CreateShortcut("{lnk_path}"); '
        f'$sc.TargetPath = "{target_exe}"; '
        f'$sc.WorkingDirectory = "{working_dir}"; '
        f'$sc.IconLocation = "{target_exe},0"; '
        f'$sc.Save()'
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
        check=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    return lnk_path


def create_uninstaller(install_dir: str, shortcut_path: str) -> str:
    uninstall_bat = os.path.join(install_dir, "uninstall.bat")
    content = f"""@echo off
chcp 65001 >nul
echo {APP_NAME} 제거 중...
if exist "{shortcut_path}" del /f /q "{shortcut_path}"
reg delete "HKLM\\{UNINSTALL_REG_KEY}" /f >nul 2>&1
cd /d "%TEMP%"
timeout /t 1 /nobreak >nul
rmdir /s /q "{install_dir}"
"""
    with open(uninstall_bat, "w", encoding="utf-8") as f:
        f.write(content)
    return uninstall_bat


def register_windows_app(install_dir: str, main_exe: str, uninstall_bat: str) -> None:
    estimated_kb = 0
    for dirpath, _, filenames in os.walk(install_dir):
        for name in filenames:
            try:
                estimated_kb += os.path.getsize(os.path.join(dirpath, name)) // 1024
            except OSError:
                pass

    with winreg.CreateKeyEx(
        winreg.HKEY_LOCAL_MACHINE,
        UNINSTALL_REG_KEY,
        0,
        winreg.KEY_WRITE,
    ) as key:
        winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, APP_NAME)
        winreg.SetValueEx(key, "DisplayVersion", 0, winreg.REG_SZ, APP_VERSION)
        winreg.SetValueEx(key, "Publisher", 0, winreg.REG_SZ, PUBLISHER)
        winreg.SetValueEx(key, "InstallLocation", 0, winreg.REG_SZ, install_dir)
        winreg.SetValueEx(key, "DisplayIcon", 0, winreg.REG_SZ, main_exe)
        winreg.SetValueEx(
            key, "UninstallString", 0, winreg.REG_SZ, f'cmd.exe /c "{uninstall_bat}"'
        )
        winreg.SetValueEx(key, "EstimatedSize", 0, winreg.REG_DWORD, max(estimated_kb, 1))
        winreg.SetValueEx(key, "NoModify", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(key, "NoRepair", 0, winreg.REG_DWORD, 1)


class InstallWorker(QThread):
    progress = pyqtSignal(int, str)
    log = pyqtSignal(str)
    finished_ok = pyqtSignal(str, str)
    failed = pyqtSignal(str)

    def __init__(self, install_dir: str, make_shortcut: bool, register_app: bool) -> None:
        super().__init__()
        self.install_dir = install_dir
        self.make_shortcut = make_shortcut
        self.register_app = register_app

    def run(self) -> None:
        try:
            archive_path = resource_path(ARCHIVE_NAME)
            if not os.path.isfile(archive_path):
                raise FileNotFoundError(f"{ARCHIVE_NAME} 파일을 찾을 수 없습니다: {archive_path}")

            seven_zip = find_7z_executable()
            if not seven_zip:
                raise RuntimeError(
                    "7z 압축 해제 도구(7z.exe / 7za.exe)를 찾을 수 없습니다. "
                    "설치 관리자 빌드 시 7z.exe를 함께 포함하세요."
                )

            self.progress.emit(15, "설치 폴더를 생성하는 중...")
            self.log.emit(f"[INFO] 설치 경로: {self.install_dir}")
            os.makedirs(self.install_dir, exist_ok=True)

            self.progress.emit(45, "EDUGUARD-Admin.7z 압축을 해제하는 중...")
            self.log.emit(f"[INFO] 7z 도구: {seven_zip}")
            subprocess.run(
                [seven_zip, "x", archive_path, f"-o{self.install_dir}", "-y"],
                check=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            self.log.emit("[OK] 압축 해제 완료")

            main_exe = find_main_exe(self.install_dir)
            if not main_exe:
                raise FileNotFoundError(f"main.exe를 찾을 수 없습니다: {self.install_dir}")
            self.log.emit(f"[OK] 실행 파일 확인: {main_exe}")

            shortcut_path = ""
            if self.make_shortcut:
                self.progress.emit(75, "바탕화면 바로가기를 만드는 중...")
                shortcut_path = create_desktop_shortcut(
                    main_exe, SHORTCUT_NAME, os.path.dirname(main_exe)
                )
                self.log.emit(f"[OK] 바탕화면 바로가기 생성: {shortcut_path}")

            if self.register_app:
                self.progress.emit(92, "Windows 앱 목록에 등록하는 중...")
                uninstall_bat = create_uninstaller(self.install_dir, shortcut_path)
                register_windows_app(self.install_dir, main_exe, uninstall_bat)
                self.log.emit("[OK] Windows 레지스트리 앱 등록 완료")

            self.progress.emit(100, "설치가 완료되었습니다.")
            self.finished_ok.emit(main_exe, shortcut_path)
        except Exception as exc:
            self.log.emit(f"[ERROR] {exc}")
            self.failed.emit(str(exc))


class WizardWindow(QMainWindow):
    STEP_TITLES = [
        ("환영합니다", "EDUGUARD Admin 설치 마법사를 시작합니다."),
        ("설치 경로 및 옵션", "설치 위치와 바로가기/앱 등록 옵션을 선택하세요."),
        ("설치 진행 중", "파일을 추출하고 시스템에 등록하고 있습니다."),
        ("설치 완료", "EDUGUARD Admin이 성공적으로 설치되었습니다."),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} 설치 마법사")
        self.setFixedSize(680, 480)
        self.main_exe_path = ""
        self.shortcut_path = ""
        self.worker = None

        self._apply_theme()
        self._build_ui()
        self._go_to_step(0)

    def _apply_theme(self) -> None:
        self.setFont(QFont("Malgun Gothic", 9))
        self.setStyleSheet("""
            QMainWindow {
                background-color: #FFFFFF;
            }
            QFrame#Header {
                background-color: #F8FAFC;
                border-bottom: 1px solid #E2E8F0;
            }
            QFrame#Footer {
                background-color: #FFFFFF;
                border-top: 1px solid #E2E8F0;
            }
            QLabel#StepBadge {
                background-color: #EFF6FF;
                color: #1D4ED8;
                border: 1px solid #BFDBFE;
                border-radius: 10px;
                padding: 3px 10px;
                font-weight: bold;
                font-size: 11px;
            }
            QLabel#HeaderTitle {
                color: #0F172A;
                font-size: 18px;
                font-weight: bold;
            }
            QLabel#HeaderSub {
                color: #475569;
                font-size: 12px;
            }
            QLabel#BodyTitle {
                color: #0F172A;
                font-size: 14px;
                font-weight: bold;
            }
            QLabel#BodyText {
                color: #334155;
                font-size: 12px;
                line-height: 1.5;
            }
            QLineEdit {
                background-color: #FFFFFF;
                color: #0F172A;
                border: 1px solid #CBD5E1;
                border-radius: 6px;
                padding: 8px 10px;
                font-size: 12px;
            }
            QLineEdit:focus {
                border: 1px solid #2563EB;
            }
            QCheckBox {
                color: #1E293B;
                font-size: 12px;
                spacing: 8px;
            }
            QTextEdit {
                background-color: #F8FAFC;
                color: #0F172A;
                border: 1px solid #CBD5E1;
                border-radius: 6px;
                padding: 8px;
                font-family: Consolas, monospace;
                font-size: 11px;
            }
            QProgressBar {
                background-color: #E2E8F0;
                border: none;
                border-radius: 5px;
                height: 12px;
                text-align: center;
            }
            QProgressBar::chunk {
                background-color: #2563EB;
                border-radius: 5px;
            }
            QPushButton {
                background-color: #FFFFFF;
                color: #1E293B;
                border: 1px solid #CBD5E1;
                border-radius: 6px;
                padding: 8px 18px;
                font-size: 12px;
                font-weight: bold;
            }
            QPushButton:hover {
                background-color: #F1F5F9;
            }
            QPushButton:disabled {
                color: #94A3B8;
                background-color: #F8FAFC;
            }
            QPushButton#PrimaryBtn {
                background-color: #2563EB;
                color: #FFFFFF;
                border: 1px solid #2563EB;
            }
            QPushButton#PrimaryBtn:hover {
                background-color: #1D4ED8;
            }
            QPushButton#PrimaryBtn:disabled {
                background-color: #93C5FD;
                border-color: #93C5FD;
            }
        """)

    def _build_ui(self) -> None:
        root = QWidget()
        self.setCentralWidget(root)
        main_layout = QVBoxLayout(root)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # 상단 헤더
        header = QFrame()
        header.setObjectName("Header")
        header_layout = QVBoxLayout(header)
        header_layout.setContentsMargins(28, 18, 28, 18)
        header_layout.setSpacing(4)

        top_row = QHBoxLayout()
        self.badge_label = QLabel("1 / 4 단계")
        self.badge_label.setObjectName("StepBadge")
        top_row.addWidget(self.badge_label)
        top_row.addStretch()
        header_layout.addLayout(top_row)

        self.header_title = QLabel()
        self.header_title.setObjectName("HeaderTitle")
        self.header_sub = QLabel()
        self.header_sub.setObjectName("HeaderSub")
        header_layout.addWidget(self.header_title)
        header_layout.addWidget(self.header_sub)
        main_layout.addWidget(header)

        # 단계 스택
        self.stack = QStackedWidget()
        self.stack.addWidget(self._page_welcome())
        self.stack.addWidget(self._page_options())
        self.stack.addWidget(self._page_progress())
        self.stack.addWidget(self._page_finish())
        main_layout.addWidget(self.stack, stretch=1)

        # 하단 버튼 바
        footer = QFrame()
        footer.setObjectName("Footer")
        footer_layout = QHBoxLayout(footer)
        footer_layout.setContentsMargins(28, 14, 28, 14)

        self.back_btn = QPushButton("이전")
        self.back_btn.clicked.connect(self._on_back)

        self.next_btn = QPushButton("다음")
        self.next_btn.setObjectName("PrimaryBtn")
        self.next_btn.clicked.connect(self._on_next)

        self.cancel_btn = QPushButton("취소")
        self.cancel_btn.clicked.connect(self.close)

        footer_layout.addStretch()
        footer_layout.addWidget(self.back_btn)
        footer_layout.addWidget(self.next_btn)
        footer_layout.addWidget(self.cancel_btn)
        main_layout.addWidget(footer)

    def _page_welcome(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(32, 28, 32, 28)
        layout.setSpacing(14)

        title = QLabel(f"{APP_NAME} 설치를 시작합니다.")
        title.setObjectName("BodyTitle")
        desc = QLabel(
            "이 마법사는 PC에 EDUGUARD Admin을 설치합니다.\n\n"
            "• 내장된 EDUGUARD-Admin.7z 압축을 해제합니다.\n"
            "• 기본 설치 경로: C:\\Program Files\\EDUGUARD\\\n"
            "• 바탕화면에 'EDUGUARD' 바로가기(main.exe)를 생성합니다.\n"
            "• Windows 앱 목록(프로그램 추가/제거)에 등록합니다."
        )
        desc.setObjectName("BodyText")
        desc.setWordWrap(True)

        layout.addWidget(title)
        layout.addWidget(desc)
        layout.addStretch()
        return page

    def _page_options(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(32, 28, 32, 28)
        layout.setSpacing(14)

        label = QLabel("설치 폴더 선택")
        label.setObjectName("BodyTitle")
        layout.addWidget(label)

        row = QHBoxLayout()
        self.path_edit = QLineEdit(DEFAULT_INSTALL_DIR)
        browse_btn = QPushButton("찾아보기")
        browse_btn.clicked.connect(self._browse_dir)
        row.addWidget(self.path_edit, stretch=1)
        row.addWidget(browse_btn)
        layout.addLayout(row)

        layout.addSpacing(8)
        self.shortcut_chk = QCheckBox(f"바탕화면에 '{SHORTCUT_NAME}' 바로가기 만들기 (main.exe)")
        self.shortcut_chk.setChecked(True)

        self.register_chk = QCheckBox("Windows 앱 목록(프로그램 추가/제거)에 등록")
        self.register_chk.setChecked(True)

        layout.addWidget(self.shortcut_chk)
        layout.addWidget(self.register_chk)
        layout.addStretch()
        return page

    def _page_progress(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(32, 24, 32, 24)
        layout.setSpacing(12)

        self.status_label = QLabel("설치를 준비 중입니다...")
        self.status_label.setObjectName("BodyTitle")
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)

        self.log_box = QTextEdit()
        self.log_box.setReadOnly(True)

        layout.addWidget(self.status_label)
        layout.addWidget(self.progress_bar)
        layout.addWidget(self.log_box, stretch=1)
        return page

    def _page_finish(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(32, 28, 32, 28)
        layout.setSpacing(14)

        title = QLabel("설치가 완료되었습니다.")
        title.setObjectName("BodyTitle")
        self.summary_label = QLabel("")
        self.summary_label.setObjectName("BodyText")
        self.summary_label.setWordWrap(True)

        self.launch_chk = QCheckBox("지금 EDUGUARD 실행 (main.exe)")
        self.launch_chk.setChecked(True)

        layout.addWidget(title)
        layout.addWidget(self.summary_label)
        layout.addWidget(self.launch_chk)
        layout.addStretch()
        return page

    def _browse_dir(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "설치 폴더 선택", self.path_edit.text())
        if folder:
            self.path_edit.setText(os.path.normpath(folder))

    def _go_to_step(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        title, sub = self.STEP_TITLES[index]
        self.badge_label.setText(f"{index + 1} / 4 단계")
        self.header_title.setText(title)
        self.header_sub.setText(sub)

        if index == 0:
            self.back_btn.setEnabled(False)
            self.next_btn.setText("다음")
            self.next_btn.setEnabled(True)
            self.cancel_btn.setEnabled(True)
        elif index == 1:
            self.back_btn.setEnabled(True)
            self.next_btn.setText("설치")
            self.next_btn.setEnabled(True)
            self.cancel_btn.setEnabled(True)
        elif index == 2:
            self.back_btn.setEnabled(False)
            self.next_btn.setText("설치 중...")
            self.next_btn.setEnabled(False)
            self.cancel_btn.setEnabled(False)
        elif index == 3:
            self.back_btn.setEnabled(False)
            self.next_btn.setText("마침")
            self.next_btn.setEnabled(True)
            self.cancel_btn.setVisible(False)

    def _on_back(self) -> None:
        idx = self.stack.currentIndex()
        if idx > 0:
            self._go_to_step(idx - 1)

    def _on_next(self) -> None:
        idx = self.stack.currentIndex()
        if idx == 0:
            self._go_to_step(1)
        elif idx == 1:
            install_dir = os.path.normpath(self.path_edit.text().strip())
            if not install_dir:
                QMessageBox.warning(self, APP_NAME, "설치 경로를 입력하세요.")
                return
            self._go_to_step(2)
            self.log_box.clear()
            self.progress_bar.setValue(0)
            self.worker = InstallWorker(
                install_dir=install_dir,
                make_shortcut=self.shortcut_chk.isChecked(),
                register_app=self.register_chk.isChecked(),
            )
            self.worker.progress.connect(self._on_progress)
            self.worker.log.connect(self.log_box.append)
            self.worker.finished_ok.connect(self._on_install_done)
            self.worker.failed.connect(self._on_install_failed)
            self.worker.start()
        elif idx == 3:
            if self.launch_chk.isChecked() and self.main_exe_path and os.path.isfile(self.main_exe_path):
                subprocess.Popen([self.main_exe_path], cwd=os.path.dirname(self.main_exe_path))
            self.close()

    def _on_progress(self, value: int, text: str) -> None:
        self.progress_bar.setValue(value)
        self.status_label.setText(text)

    def _on_install_done(self, main_exe: str, shortcut_path: str) -> None:
        self.main_exe_path = main_exe
        self.shortcut_path = shortcut_path
        lines = [
            f"• 설치 위치: {os.path.normpath(self.path_edit.text())}",
            f"• 실행 파일: {main_exe}",
        ]
        if shortcut_path:
            lines.append(f"• 바탕화면 바로가기: {shortcut_path}")
        if self.register_chk.isChecked():
            lines.append("• Windows 앱 등록: 완료")
        self.summary_label.setText("\n".join(lines))
        self._go_to_step(3)

    def _on_install_failed(self, error_msg: str) -> None:
        QMessageBox.critical(self, "설치 오류", error_msg)
        self._go_to_step(1)


if __name__ == "__main__":
    elevate_if_needed()
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv)
    win = WizardWindow()
    win.show()
    sys.exit(app.exec_())

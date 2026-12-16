import ctypes
import sys
from functools import partial

from PySide6.QtWidgets import QMainWindow

from frontend.pages.output_page import OutputPageController
from frontend.pages.trim_page import TrimPageController
from frontend.pages.upload_page import UploadPageController
from frontend.recent_files_controller import RecentFilesController
from ui.main_window_ui import Ui_main_window

UPLOAD_PAGE, TRIM_PAGE, OUTPUT_PAGE = range(3)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.ui = Ui_main_window()
        self.ui.setupUi(self)
        self.setStyleSheet(self.styleSheet())
        self.setWindowTitle("Surface Surfer")
        self._enable_dark_title_bar()

        self.upload_page = UploadPageController(self, self.ui)
        self.trim_page = TrimPageController(self, self.ui)
        self.output_page = OutputPageController(self, self.ui)
        self.recent_files = RecentFilesController(self.ui.recent_files_list, self)

        self.upload_page.video_loaded.connect(self.recent_files.add)
        self.upload_page.video_loaded.connect(self._on_video_loaded)
        self.upload_page.preview_ready.connect(self.recent_files.set_preview)
        self.upload_page.preview_ready.connect(self.trim_page.set_thumbnails)
        self.upload_page.video_removed.connect(self.trim_page.clear)
        self.upload_page.video_removed.connect(self.output_page.clear)
        self.recent_files.video_selected.connect(self.upload_page.load_cached)

        self._task_buttons = [self.ui.task_button_1, self.ui.task_button_2,
                              self.ui.task_button_3]
        for index, button in enumerate(self._task_buttons):
            button.clicked.connect(partial(self.show_page, index))
        self.upload_page.continue_requested.connect(partial(self.show_page, TRIM_PAGE))
        self.ui.back_button.clicked.connect(partial(self.show_page, UPLOAD_PAGE))
        self.ui.continue_to_stitching_button.clicked.connect(self._start_stitching)
        self.ui.output_back_button.clicked.connect(partial(self.show_page, TRIM_PAGE))
        self.show_page(UPLOAD_PAGE)

    def show_page(self, index: int):
        if index != TRIM_PAGE:
            self.trim_page.pause()
        self.ui.page_stack.setCurrentIndex(index)
        self._task_buttons[index].setChecked(True)

    def closeEvent(self, event):
        self.upload_page.shutdown()
        self.trim_page.shutdown()
        self.output_page.shutdown()
        super().closeEvent(event)

    def _on_video_loaded(self, info):
        self.trim_page.set_video(info, self.upload_page.frames)
        self.output_page.set_video(info)

    def _start_stitching(self):
        selection = self.trim_page.selection()
        if selection is None:
            return
        self.show_page(OUTPUT_PAGE)
        self.output_page.start(selection)

    def _enable_dark_title_bar(self):
        if sys.platform == "win32":
            hwnd = int(self.winId())
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(ctypes.c_int(1)), 4)
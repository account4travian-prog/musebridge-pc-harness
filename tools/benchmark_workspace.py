"""Measure workspace rendering and sidebar SQL using disposable Qt fixtures."""
import argparse
from collections import OrderedDict
import json
import os
from pathlib import Path
from statistics import median
import sys
from tempfile import TemporaryDirectory
from time import perf_counter


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--checkout', type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    sys.path.insert(0, str(args.checkout.resolve()))
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'

    from PySide6.QtCore import QEventLoop, QTimer
    from PySide6.QtWidgets import QApplication
    from musebridge.app import Window, Worker
    from musebridge.storage import Store
    from musebridge import presentation

    app = QApplication([])
    with TemporaryDirectory() as directory:
        window = Window(Worker(Store(directory)))
        try:
            window.resize(960, 720)
            window.show()
            window.activity_timer.stop()
            app.processEvents()

            parses = 0
            original = presentation.markdown_fragment

            def count_parse(text):
                nonlocal parses
                parses += 1
                return original(text)

            presentation.markdown_fragment = count_parse
            body = '### Result\n\nA change with **details**.\n\n- File A\n- File B\n\n```python\npass\n```'
            window.rows = OrderedDict(
                (str(i), ('Muse' if i % 2 else 'You', f'{i}\n\n{body}')) for i in range(80)
            )
            window.render_messages(True)
            trials = []
            for trial in range(3):
                identifier = f'answer-{trial}'
                window.show_message(identifier, 'Muse', 'Beginning')
                parses = 0
                slices = []
                start = perf_counter()
                for update in range(1, 46):
                    tick = perf_counter()
                    window.show_message(identifier, 'Muse', 'Beginning\n\n' + ('More text. ' * update))
                    app.processEvents()
                    slices.append((perf_counter() - tick) * 1000)
                dispatch_ms = (perf_counter() - start) * 1000
                # Let the candidate's deferred paint finish before reading its Markdown count.
                loop = QEventLoop()
                QTimer.singleShot(120, loop.quit)
                loop.exec()
                assert 'More text. ' * 44 in window.chat.toPlainText()
                trials.append({
                    'dispatch_ms': round(dispatch_ms, 2),
                    'median_update_ms': round(median(slices), 2),
                    'markdown_parses': parses,
                })

            for i in range(50):
                window.worker.catalog.create_conversation(f'Session {i}')
            window.refresh_conversations()
            queries = []
            window.worker.catalog.db.set_trace_callback(queries.append)
            try:
                window.refresh_activity()
            finally:
                window.worker.catalog.db.set_trace_callback(None)
            print(json.dumps({'stream': trials, 'chat_refresh_sql_statements': len(queries)}, indent=2))
        finally:
            window.close()
            app.processEvents()


if __name__ == '__main__':
    main()

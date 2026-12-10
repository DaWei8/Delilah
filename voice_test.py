"""Record yourself reading short sentences so Delilah can test which speech model understands your
voice best. Recordings stay on this computer (voice_test/)."""
import paths
import json
import subprocess
import sys
import time
import wave
from pathlib import Path

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import QApplication, QHBoxLayout, QLabel, QProgressBar, QVBoxLayout, QWidget

import config
import ui_kit as ui

OUT = paths.cache("voice_test")

# Delilah commands plus everyday sentences with sounds that differ most between accents
# (th, short/long vowels, r, stress on long words), Nigerian names and places, numbers and money.
SENTENCES = [
    "What's the weather like in Lagos this afternoon?",
    "Remind me to call Tunde at three thirty.",
    "Open WhatsApp and read my last message.",
    "Set a timer for twenty five minutes.",
    "Add buy bread and eggs to my to-do list.",
    "Play some Burna Boy on Spotify.",
    "What's on my calendar for Thursday?",
    "Send three thousand five hundred naira to Chioma.",
    "Search for the cheapest flight from Abuja to Port Harcourt.",
    "Read me the latest technology news.",
    "Pause the music and turn the volume down.",
    "Take notes, this meeting is about the marketing budget.",
    "Summarise this document in three short points.",
    "I think the third thing they said was worth thinking about.",
    "The weather was much better than we thought it would be.",
    "Her birthday party is on the thirteenth of February.",
    "We should probably reschedule the appointment to Wednesday evening.",
    "The government announced new policies for small businesses yesterday.",
    "My brother works at the hospital in Ibadan.",
    "Can you explain how compound interest actually works?",
    "Turn off the lights in the living room.",
    "Write an email to Mrs Adeyemi thanking her for the documents.",
    "How much is one dollar in naira today?",
    "Never mind, go to sleep.",
]


class Recorder(QWidget):
    def __init__(self):
        super().__init__()
        OUT.mkdir(exist_ok=True)
        (OUT / "sentences.json").write_text(json.dumps(SENTENCES, indent=1))
        self.setWindowTitle("Delilah · voice test")
        self.resize(760, 420)
        self.i = 0
        self.proc = None
        self.t0 = 0.0
        v = QVBoxLayout(self)
        v.setContentsMargins(32, 28, 32, 28)
        v.setSpacing(14)
        v.addWidget(ui.text("Read each sentence the way you normally talk to Delilah", "heading"))
        v.addWidget(ui.text("Press Space (or the button) to start, read the sentence, press Space again to stop. "
                            "Don't try to sound different: your normal voice is what we're testing.", "small", wrap=True))
        self.bar = QProgressBar()
        self.bar.setRange(0, len(SENTENCES))
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        v.addWidget(self.bar)
        self.count = ui.text("", "small")
        v.addWidget(self.count)
        self.sentence = QLabel("")
        self.sentence.setWordWrap(True)
        self.sentence.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sentence.setStyleSheet("font-size: 26px; font-weight: 600; padding: 18px;")
        self.sentence.setMinimumHeight(130)
        v.addWidget(self.sentence, 1)
        self.status = ui.text("", "small")
        self.status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.addWidget(self.status)
        h = QHBoxLayout()
        self.back = ui.button("Back", "ghost", self._back)
        self.rec = ui.button("Start recording", "primary", self._toggle, ico="record")
        self.rec.setMinimumWidth(220)
        self.skip = ui.button("Skip", "ghost", self._next)
        h.addWidget(self.back)
        h.addStretch()
        h.addWidget(self.rec)
        h.addStretch()
        h.addWidget(self.skip)
        v.addLayout(h)
        QShortcut(QKeySequence(Qt.Key.Key_Space), self, activated=self._toggle)
        self.tick = QTimer(self, interval=200, timeout=self._tick)
        self._show()

    def _path(self, i):
        return OUT / f"{i + 1:02d}.wav"

    def _show(self):
        done = sum(self._path(k).exists() for k in range(len(SENTENCES)))
        self.bar.setValue(done)
        self.count.setText(f"Sentence {self.i + 1} of {len(SENTENCES)}  ·  {done} recorded")
        self.sentence.setText(SENTENCES[self.i])
        self.status.setText("Already recorded. Press Space to record it again." if self._path(self.i).exists() else "")
        self.back.setEnabled(self.i > 0)

    def _toggle(self):
        if self.proc is None:
            self.raw = OUT / "_rec.raw"
            self.fh = open(self.raw, "wb")
            self.proc = subprocess.Popen(["parec", "--format=s16le", "--rate=16000", "--channels=1",
                                          "--latency-msec=50"], stdout=self.fh)
            self.t0 = time.time()
            self.rec.setText("Stop  ·  0.0 s")
            self.tick.start()
        else:
            time.sleep(0.25)                     # don't clip the last word
            self.proc.terminate()
            self.proc.wait()
            self.fh.close()
            self.proc = None
            self.tick.stop()
            data = self.raw.read_bytes()
            self.raw.unlink(missing_ok=True)
            if len(data) < 16000:                # under half a second: a slip of the key
                self.status.setText("That was too short. Press Space and try again.")
                self.rec.setText("Start recording")
                return
            with wave.open(str(self._path(self.i)), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(16000)
                w.writeframes(data)
            self.rec.setText("Start recording")
            self._next()

    def _tick(self):
        self.rec.setText(f"Stop  ·  {time.time() - self.t0:.1f} s")

    def _next(self):
        if self.proc is not None:
            return
        if self.i + 1 < len(SENTENCES):
            self.i += 1
            self._show()
        else:
            done = sum(self._path(k).exists() for k in range(len(SENTENCES)))
            (OUT / "DONE").write_text(str(done))
            self.sentence.setText("All done, thank you!\nYou can close this window.")
            self.status.setText(f"{done} sentences recorded.")
            self.bar.setValue(done)
            self.rec.setEnabled(False)

    def _back(self):
        if self.proc is None and self.i > 0:
            self.i -= 1
            self._show()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    ui.load_fonts()
    ui.apply_theme(config.THEME)
    app.setStyleSheet(ui.QSS)
    w = Recorder()
    w.show()
    sys.exit(app.exec())

# Winamp Access: NVDA app module for Winamp.
# Copyright (C) 2026 Yamuna Jivana Dasa <ykhandoo@gmail.com>
# This file is covered by the GNU General Public License, version 2 (GPL-2.0).
# See the LICENSE file at https://github.com/ykhandoo108/WinampAccess for the full text.
#
# Credits: some keyboard commands follow older JAWS scripts for Winamp and the ExtendedWinamp add-on
# (Hrvoje Katic, Beka Gozalishvili and the NVDA add-on team), which is itself based on NVDA's own Winamp support
# (NVDA Contributors).

import os
import time
from ctypes import Structure, byref, c_int32, c_int, c_wchar, sizeof, windll

import addonHandler
import api
import controlTypes
import core
import gui
import speech
import ui
import winKernel
import winUser
import wx
import appModuleHandler
from keyboardHandler import KeyboardInputGesture
from logHandler import log
from NVDAObjects.IAccessible import IAccessible
from scriptHandler import script
from speech.commands import BreakCommand

from . import bookmarks, mail, prompt, settings, speed, winapi

addonHandler.initTranslation()


# ----------------------------------------------------------------------------------------------------------------------
# Winamp's remote control interface. Commands are sent to a Winamp window as a user message, with the command number
# in the last parameter.
# ----------------------------------------------------------------------------------------------------------------------

WINAMP_MESSAGE = winUser.WM_USER

CMD_IS_PLAYING = 104  # 1 while playing, 3 while paused, 0 when stopped
CMD_GET_OUTPUT_TIME = 105  # first parameter: 0 = position in ms, 1 = track length in s, 2 = track length in ms
CMD_JUMP_TO_TIME = 106
CMD_SET_PLAYLIST_POSITION = 121
CMD_CLEAR_PLAYLIST = 101
CMD_PLAY_FILE_UNICODE = 1100  # sent to Winamp as text, adds a file to the end of the playlist
CMD_PLAYLIST_FILE = 211  # the file name of a playlist item, as a pointer inside Winamp
CMD_PLAYLIST_FILE_UNICODE = 214
CMD_VOLUME = 122
CMD_PANNING = 123
CMD_PLAYLIST_LENGTH = 124
CMD_PLAYLIST_POSITION = 125  # the item that is playing, or was last played
CMD_EQUALIZER_GET = 127
CMD_EQUALIZER_SET = 128
CMD_SHUFFLE = 250
CMD_REPEAT = 251
CMD_NEXT_SELECTED_ITEM = 3029
CMD_PLAYLIST_ENTRY_INFO = 201  # sent to the playlist editor window; the parameter is a structure inside Winamp

WM_COMMAND = 0x0111
WINAMP_PLAY = 40045
WINAMP_PAUSE = 40046  # pauses, or carries on if paused

QUERY = -666  # what Winamp expects in place of a new value when you only want to read the current one

WINAMP_CLASS = "Winamp v1.x"
PLAYLIST_CLASS = "Winamp PE"
EQUALIZER_CLASS = "Winamp EQ"
# The kinds of control in Bookamp's window, which is recognised by its title.
BOOKAMP_CONTROL_CLASSES = ("msctls_trackbar32", "Button", "ComboBox", "Static")

# ----------------------------------------------------------------------------------------------------------------------
# Limits and settings
# ----------------------------------------------------------------------------------------------------------------------

PAN_LEFT, PAN_RIGHT, PAN_STEP = -127, 127, 4
PAN_HALF = 64  # 50% of the way from the center, which speaks as "50%"
VOLUME_MAX = 255
# Winamp wraps some values round when a key pushes them past an end, so that fully left becomes fully right.
# A single key press never moves a value this far, so a change this big means it wrapped.
PAN_WRAP_JUMP = 128
EQ_WRAP_JUMP = 32
# A held key can make Winamp wrap a value round between two presses. The last value seen is remembered for this long (s).
WRAP_MEMORY = 1.0

# Winamp reports each equalizer value as a number from 0 (top of the slider, +12 dB) to 63 (bottom, -12 dB).
EQ_BANDS = 10
EQ_PREAMP_SLOT = 10
EQ_ENABLED_SLOT = 11
EQ_TOP, EQ_FLAT, EQ_BOTTOM = 0, 31, 63
EQ_RANGE_DB = 12.0
# The frequencies printed under the ten sliders on Winamp's equalizer, in Hz.
EQ_FREQUENCIES = (70, 180, 320, 600, 1000, 3000, 6000, 12000, 14000, 16000)
# The keys that raise and lower bands 1 to 10 in Winamp's equalizer window.
EQ_RAISE_KEYS = "1234567890"
EQ_LOWER_KEYS = "qwertyuiop"
# The changes that must be confirmed first, and the value each one sets.
EQ_CHANGES = {"maximum": EQ_TOP, "minimum": EQ_BOTTOM, "flat": EQ_FLAT}
EQ_CONFIRM_TIMEOUT = 30000  # ms
PREAMP = "preamp"  # stands for the preamp where a band number would go

# Panning presets for every Winamp window: key, script name, position, what is spoken, and the input help.
PAN_PRESETS = (
	("h", "HardLeft", PAN_LEFT, _("Pan left"), _("Pans hard left")),
	("j", "HalfLeft", -PAN_HALF, _("Pan half left"), _("Pans 50% left")),
	("k", "Center", 0, _("Pan center"), _("Pans to the center")),
	("l", "HalfRight", PAN_HALF, _("Pan half right"), _("Pans 50% right")),
	(";", "HardRight", PAN_RIGHT, _("Pan right"), _("Pans hard right")),
)

# After a key is passed to Winamp, its effect is checked for every SETTLE_INTERVAL ms, giving up after SETTLE_ATTEMPTS.
SETTLE_INTERVAL = 30
SETTLE_ATTEMPTS = 6
# Moving or selecting in the playlist editor: Winamp is asked every LANDING_INTERVAL ms where the selection is, and the
# item is spoken once it has changed and has stopped changing. Gives up after LANDING_ATTEMPTS if nothing changes.
LANDING_INTERVAL = 30  # ms
LANDING_ATTEMPTS = 14
COUNT_PAUSE = 50  # ms between an item and the number selected
# How long to wait after passing a key to Winamp before asking Winamp what changed, when the change can't be detected.
FEEDBACK_DELAY = 100  # ms
# Moving a playlist item all the way to one end is done in batches of key presses, so that Winamp's input is not flooded.
KEY_BATCH_SIZE = 40
KEY_BATCH_PAUSE = 15  # ms

# The volume presets that Page Up and Page Down step through, in percent, from the bottom to the top. Shift+Home is 50.
VOLUME_PRESETS = (0, 20, 40, 60, 80, 100)
VOLUME_HALF = 50
VOLUME_QUESTION = "volume"  # stands for the volume where a band number or the preamp would go in a question

# Winamp's Library window is closed this long (in ms) after the add-on starts, a few times in case it opens late.
LIBRARY_CLOSE_DELAYS = (1500, 4000, 8000)
# Winamp has no documented command for its Library window, so Winamp's own Alt+L key is used to hide it. It is sent at
# most this many times, and only while Winamp itself is the active program, so that it can never open the window.
LIBRARY_MAX_TOGGLES = 2
LIBRARY_VERIFY_DELAY = 700  # ms to let Winamp react to Alt+L before checking, and closing the window if it is still there
LIBRARY_AFTER_FOCUS = 600  # ms after Winamp first gets the focus

# Winamp's own Left and Right keys seek by this much.
NATIVE_SEEK_MS = 5000

# Winamp's own keys, so that Input help can say what they do. Each is passed on to Winamp unchanged.
# (where, key, script name, what it does, whether it changes what is playing)
# "all": every Winamp window; "common": main window and playlist editor; "main": main window only.
# Alt+3 is left out of the equalizer because Alt+digits flatten bands there. Numeric keypad keys are left out because
# NVDA uses them too.
NATIVE_KEYS = (
	("all", "z", "Previous", "Previous track", True),
	("all", "x", "Play", "Play", True),
	("all", "c", "Pause", "Play or pause", True),
	("all", "v", "Stop", "Stop", True),
	("all", "b", "Next", "Next track", True),
	("all", "control+z", "FirstTrack", "First track", True),
	("all", "control+b", "LastTrack", "Last track", True),
	("all", "shift+v", "StopFade", "Stop with fadeout", True),
	("all", "control+v", "StopAfter", "Stop after the current track", True),
	("all", "l", "OpenFile", "Open file", False),
	("all", "shift+l", "OpenFolder", "Open folder", False),
	("all", "control+l", "OpenLocation", "Open location", False),
	("all", "j", "JumpToFile", "Jump to file", False),
	("all", "control+p", "Preferences", "Open preferences", False),
	("all", "alt+w", "ToggleMain", "Show or hide the main window", False),
	("all", "alt+e", "TogglePlaylist", "Show or hide the playlist editor", False),
	("all", "alt+g", "ToggleEqualizer", "Show or hide the graphic equalizer", False),
	("all", "alt+l", "ToggleLibrary", "Show or hide the library", False),
	("all", "alt+v", "ToggleVideo", "Show or hide the video window", False),
	("all", "alt+s", "SkinBrowser", "Open the skin browser", False),
	("all", "alt+f", "MainMenu", "Open Winamp's main menu", False),
	("all", "alt+k", "VisualizationSettings", "Visualization settings", False),
	("all", "control+k", "VisualizationStart", "Start or stop the visualization", False),
	("all", "control+shift+k", "VisualizationWindow", "Show or hide the visualization window", False),
	("all", "alt+m", "Minimize", "Minimize Winamp", False),
	("common", "alt+3", "FileInfo", "View file information", False),
	("main", "control+d", "DoubleSize", "Toggle double size", False),
	("main", "control+t", "TimeDisplay", "Toggle elapsed and remaining time display", False),
	("main", "control+w", "Windowshade", "Toggle windowshade mode", False),
)


# ----------------------------------------------------------------------------------------------------------------------
# Turning numbers into speech
# ----------------------------------------------------------------------------------------------------------------------

def toSigned(number):
	"""Winamp's answers arrive as unsigned numbers of unknown width. This reads them as signed 32 bit numbers."""
	return c_int32(int(number) & 0xFFFFFFFF).value


def normalizePanning(reported):
	"""Turns Winamp's answer for the panning into a number from PAN_LEFT to PAN_RIGHT.
	An answer between 128 and 255 is a negative number that lost its sign, so it is made negative again.
	This stops fully left from ever being read as a position on the right."""
	value = toSigned(reported)
	if 128 <= value <= 255:
		value -= 256
	return max(PAN_LEFT, min(PAN_RIGHT, value))


def describePanning(pan):
	if pan == 0:
		return _("center")
	percent = int(round(abs(pan) * 100.0 / PAN_RIGHT))
	if pan < 0:
		# Translators: Spoken when panning left. {percent} is a number from 1 to 100.
		return _("left {percent}%").format(percent=percent)
	# Translators: Spoken when panning right. {percent} is a number from 1 to 100.
	return _("right {percent}%").format(percent=percent)


def describeVolume(volume):
	volume = max(0, min(VOLUME_MAX, volume))
	if volume == 0:
		return _("mute")
	return "%d%%" % int(round(volume * 100.0 / VOLUME_MAX))


def eqLevel(reported):
	"""Converts a number from Winamp's equalizer (0 to 63) to decibels. Flat is exactly 0 and the ends are +12 and -12."""
	reported = max(EQ_TOP, min(EQ_BOTTOM, reported))
	if reported <= EQ_FLAT:
		return (EQ_FLAT - reported) * EQ_RANGE_DB / (EQ_FLAT - EQ_TOP)
	return (EQ_FLAT - reported) * EQ_RANGE_DB / (EQ_BOTTOM - EQ_FLAT)


def describeEqLevel(reported):
	return "%.1f" % eqLevel(reported)


def describeFrequency(hertz):
	if hertz >= 1000:
		# Translators: A frequency in kilohertz, for example "12 kHz".
		return _("%g kHz") % (hertz / 1000.0)
	# Translators: A frequency in hertz, for example "320 Hz".
	return _("%d Hz") % hertz


def describeDuration(seconds):
	seconds = max(0, int(seconds))
	hours, rest = divmod(seconds, 3600)
	minutes, seconds = divmod(rest, 60)
	parts = []
	if hours:
		parts.append(_("%d hour") % hours if hours == 1 else _("%d hours") % hours)
	if minutes:
		parts.append(_("%d minute") % minutes if minutes == 1 else _("%d minutes") % minutes)
	if seconds or not parts:
		parts.append(_("%d second") % seconds if seconds == 1 else _("%d seconds") % seconds)
	return ", ".join(parts)


def _clipboardNotice(address):
	return _("The developer's address, {address}, has been copied to the clipboard.").format(address=address)


class PlaylistEntryInfo(Structure):
	"""The structure Winamp fills in with the title and length of a playlist item."""
	_fields_ = [
		("index", c_int),
		("title", c_wchar * 256),
		("length", c_wchar * 16),
	]


# ----------------------------------------------------------------------------------------------------------------------
# The app module: talks to Winamp and keeps the state shared by all the Winamp windows.
# ----------------------------------------------------------------------------------------------------------------------

class AppModule(appModuleHandler.AppModule):

	def __init__(self, *args, **kwargs):
		super().__init__(*args, **kwargs)
		self._mainWindow = 0
		self.lastWinampWindow = None  # the Winamp window that had the focus last
		self.speed = speed.SpeedControl(self)
		# The playlist editor's size and position before it was made as tall as the screen.
		self._playlistRestore = None
		# What Winamp last reported for the panning, and what we last set, so that panning can be tracked reliably.
		self._panSet = None
		self._panReported = None
		# The last panning and equalizer values seen while passing Winamp's own keys through, to catch wrapping round.
		self._panSeen = {}
		self._eqSeen = {}
		# Spoken feedback that waits for Winamp to finish processing a key.
		self._feedback = {}
		self._feedbackTimer = None
		self._feedbackDelay = FEEDBACK_DELAY
		self._settleTimer = None
		# A change to the volume, an equalizer band or the preamp that is waiting for Enter or Escape,
		# and the kind of Winamp window it was asked in.
		self._question = None
		self._questionTimer = None
		self._questionClass = None
		# A series of key presses being sent to Winamp in batches.
		self._keyTimer = None
		# The Library window is not wanted: it would get in the way when moving between Winamp's windows.
		self._libraryTimers = [core.callLater(delay, self.closeLibrary) for delay in LIBRARY_CLOSE_DELAYS]
		self._libraryToggles = 0
		self._libraryChecked = False
		self._libraryVerifyTimer = None
		# Winamp does not update the position of a paused track when we seek, so the position we sought to is kept.
		# (milliseconds, playlist position, what Winamp reported at the time), or None.
		self._shadow = None
		self._lastJump = None

	def terminate(self):
		self.restorePlaylist()
		self.speed.terminate()
		for timer in self._libraryTimers:
			self._stopTimer(timer)
		self._stopTimer(self._libraryVerifyTimer)
		self.cancelQuestion()
		self.cancelKeySeries()
		self.cancelSettle()
		self._stopTimer(self._feedbackTimer)
		self._feedbackTimer = None
		super().terminate()

	def chooseNVDAObjectOverlayClasses(self, obj, clsList):
		windowClass = obj.windowClassName
		if windowClass == WINAMP_CLASS:
			clsList.insert(0, MainWindow)
		elif windowClass == PLAYLIST_CLASS:
			clsList.insert(0, PlaylistEditor)
		elif windowClass == EQUALIZER_CLASS:
			clsList.insert(0, Equalizer)
		elif windowClass in BOOKAMP_CONTROL_CLASSES and winapi.root_title(obj.windowHandle).strip().lower() == "bookamp":
			clsList.insert(0, BookampWindow)

	def event_gainFocus(self, obj, nextHandler):
		windowClass = obj.windowClassName
		if windowClass in (WINAMP_CLASS, PLAYLIST_CLASS, EQUALIZER_CLASS):
			self.lastWinampWindow = obj.windowHandle
			if not self._libraryChecked:
				# Winamp is the active program now, which is when its Library window can be hidden most reliably.
				self._libraryChecked = True
				self._libraryTimers.append(core.callLater(LIBRARY_AFTER_FOCUS, self.closeLibrary))
			# The playlist editor is made as tall as the screen while it is in use, so that selecting reaches every
			# item that can be shown. It goes back to its normal size when another Winamp window is used.
			if windowClass == PLAYLIST_CLASS:
				self.enlargePlaylist(obj.windowHandle)
			else:
				self.restorePlaylist()
		# A question only makes sense in the window it was asked in.
		if self._question is not None and windowClass != self._questionClass:
			self.cancelQuestion()
		nextHandler()

	def event_appModule_loseFocus(self):
		self.restorePlaylist()
		self.cancelQuestion()
		self.cancelKeySeries()
		self.cancelSettle()

	# -- talking to Winamp ---------------------------------------------------------------------------------------------

	@property
	def mainWindow(self):
		"""The handle of Winamp's main window, found again if Winamp was started or restarted after NVDA."""
		handle = self._mainWindow
		if not handle or not windll.user32.IsWindow(handle):
			handle = self._mainWindow = windll.user32.FindWindowW(WINAMP_CLASS, None)
		return handle

	def ask(self, command, parameter=0):
		"""Sends a command to Winamp's main window and returns its answer as a signed number."""
		return toSigned(winUser.sendMessage(self.mainWindow, WINAMP_MESSAGE, parameter, command))

	@property
	def jumpSeconds(self):
		return settings.get("jumpSeconds")

	@jumpSeconds.setter
	def jumpSeconds(self, seconds):
		settings.put("jumpSeconds", seconds)

	@property
	def reviewSeconds(self):
		return settings.get("reviewSeconds")

	@reviewSeconds.setter
	def reviewSeconds(self, seconds):
		settings.put("reviewSeconds", seconds)

	@staticmethod
	def speaksVolumePanning():
		return settings.get("speakVolumePanning")

	@staticmethod
	def speaksEqualizer():
		return settings.get("speakEqualizer")

	@staticmethod
	def _stopTimer(timer):
		if timer is not None:
			try:
				timer.Stop()
			except Exception:
				pass

	@staticmethod
	def _remember(memory, key, value):
		memory[key] = (value, time.monotonic())

	@staticmethod
	def _jumped(memory, key, value, limit):
		"""Whether a value is much further from the one seen a moment ago than a single key press could take it."""
		entry = memory.get(key)
		return entry is not None and time.monotonic() - entry[1] < WRAP_MEMORY and abs(value - entry[0]) > limit

	# -- spoken feedback that waits for Winamp ----------------------------------------------------------------------------

	def queueFeedback(self, key, textFunc, delay=FEEDBACK_DELAY):
		"""Arranges for textFunc() to be spoken a little later, once Winamp has dealt with a key that was passed to it.
		A request with the same key replaces the earlier one, so a held key gives one announcement.
		Requests with different keys made close together are spoken together, in the order they were made."""
		self._feedback.pop(key, None)
		self._feedback[key] = textFunc
		if self._feedbackTimer is not None:
			self._stopTimer(self._feedbackTimer)
			self._feedbackDelay = max(self._feedbackDelay, delay)
		else:
			self._feedbackDelay = delay
		self._feedbackTimer = core.callLater(self._feedbackDelay, self._speakFeedback)

	def _speakFeedback(self):
		self._feedbackTimer = None
		textFuncs = list(self._feedback.values())
		self._feedback.clear()
		texts = []
		for textFunc in textFuncs:
			try:
				text = textFunc()
				if text:
					texts.append(text)
			except Exception:
				log.debugWarning("Winamp Access: could not work out what to say", exc_info=True)
		if texts:
			ui.message(". ".join(texts))

	def whenSettled(self, isDone, report):
		"""Calls report() as soon as isDone() says that Winamp has dealt with a key that was passed to it,
		or after a short wait if it never says so (for example when a key changes nothing).
		A newer request replaces an older one that is still waiting."""
		self.cancelSettle()
		attempts = [0]

		def check():
			self._settleTimer = None
			attempts[0] += 1
			try:
				done = isDone()
			except Exception:
				log.debugWarning("Winamp Access: could not check Winamp", exc_info=True)
				done = True
			if done or attempts[0] >= SETTLE_ATTEMPTS:
				report()
			else:
				self._settleTimer = core.callLater(SETTLE_INTERVAL, check)

		self._settleTimer = core.callLater(SETTLE_INTERVAL, check)

	def whenLanded(self, before, report):
		"""Calls report(selection) once the playlist selection has moved on from what it was before a key was passed to
		Winamp and has stopped moving, so that the item the selection landed on is the one that is spoken. If the key
		changes nothing, it is called after a short wait. A newer request replaces an older one that is still waiting."""
		self.cancelSettle()
		state = {"attempts": 0, "last": None}

		def check():
			self._settleTimer = None
			state["attempts"] += 1
			try:
				now = self.selectedItems()
			except Exception:
				log.debugWarning("Winamp Access: could not read the playlist selection", exc_info=True)
				now = before
			landed = now != before and now == state["last"]
			state["last"] = now
			if landed or state["attempts"] >= LANDING_ATTEMPTS:
				report(now)
			else:
				self._settleTimer = core.callLater(LANDING_INTERVAL, check)

		self._settleTimer = core.callLater(LANDING_INTERVAL, check)

	def cancelSettle(self):
		self._stopTimer(self._settleTimer)
		self._settleTimer = None

	# -- playback state, volume and panning ---------------------------------------------------------------------------------

	def isShuffleOn(self):
		return bool(self.ask(CMD_SHUFFLE))

	def isRepeatOn(self):
		return bool(self.ask(CMD_REPEAT))

	def getVolume(self):
		return max(0, min(VOLUME_MAX, self.ask(CMD_VOLUME, QUERY)))

	def setVolume(self, volume):
		self.ask(CMD_VOLUME, volume)

	def _readPanning(self):
		return normalizePanning(self.ask(CMD_PANNING, QUERY))

	def _writePanning(self, pan):
		self._panSeen.clear()
		self.ask(CMD_PANNING, pan)
		self._panSet = pan
		self._panReported = self._readPanning()

	def currentPanning(self):
		"""The panning position. If Winamp reports exactly what it reported right after we last set the panning, nobody
		else has touched it, and the position we set is the one to trust."""
		reported = self._readPanning()
		if self._panSet is not None and reported == self._panReported:
			return self._panSet
		return reported

	def movePanning(self, steps):
		"""Pans by the given number of steps and stops at either end instead of going round. Returns the new position."""
		new = max(PAN_LEFT, min(PAN_RIGHT, self.currentPanning() + steps))
		if new != self._readPanning():
			self._writePanning(new)
		return new

	def setPanning(self, pan):
		self._writePanning(max(PAN_LEFT, min(PAN_RIGHT, pan)))

	def passPanningKey(self, gesture, towardsRight):
		"""Lets Winamp pan with its own key, speaks the result, and stops Winamp from wrapping round at an end."""
		edge = PAN_RIGHT if towardsRight else PAN_LEFT
		before = self.currentPanning()
		if self._jumped(self._panSeen, "pan", before, PAN_WRAP_JUMP):
			# A held key made Winamp wrap round between two presses.
			self._writePanning(edge)
			before = edge
		self._remember(self._panSeen, "pan", before)
		self._panSet = None  # Winamp is about to change it, so what we set is out of date
		if before == edge:
			self._feedback.pop("pan", None)
			if self.speaksVolumePanning():
				ui.message(describePanning(before))
			return
		gesture.send()

		def speak():
			after = self._readPanning()
			if abs(after - before) > PAN_WRAP_JUMP:
				self._writePanning(edge)
				after = edge
			self._remember(self._panSeen, "pan", after)
			return describePanning(after) if self.speaksVolumePanning() else ""

		self.queueFeedback("pan", speak)

	# -- playing and pausing, the volume presets ----------------------------------------------------------------------------

	def togglePlayback(self):
		"""Pauses while playing, carries on while paused, and starts playing when stopped."""
		state = self.ask(CMD_IS_PLAYING)
		self.clearShadow()
		winUser.sendMessage(self.mainWindow, WM_COMMAND, WINAMP_PLAY if state == 0 else WINAMP_PAUSE, 0)

	def playState(self):
		"""1 while playing, 3 while paused, 0 when stopped."""
		return self.ask(CMD_IS_PLAYING)

	def startPlayback(self):
		self.clearShadow()
		winUser.sendMessage(self.mainWindow, WM_COMMAND, WINAMP_PLAY, 0)

	def pausePlayback(self):
		"""Pauses a track that is playing."""
		self.clearShadow()
		winUser.sendMessage(self.mainWindow, WM_COMMAND, WINAMP_PAUSE, 0)

	def resumePlayback(self):
		"""Carries on playing a paused track."""
		self.clearShadow()
		winUser.sendMessage(self.mainWindow, WM_COMMAND, WINAMP_PAUSE, 0)

	def playlistFile(self, index):
		"""The full path of a playlist item, or None if Winamp doesn't give one."""
		if index is None or index < 0:
			return None
		window = self.mainWindow
		pid = winapi.process_of(window)
		for command, unicode in ((CMD_PLAYLIST_FILE_UNICODE, True), (CMD_PLAYLIST_FILE, False)):
			address = int(winUser.sendMessage(window, WINAMP_MESSAGE, index, command)) & 0xFFFFFFFF
			if not address:
				continue
			try:
				text = winapi.read_remote_string(pid, address, unicode)
			except Exception:
				log.debugWarning("Winamp Access: could not read a file name from Winamp", exc_info=True)
				continue
			if text:
				return text
		return None

	def currentFile(self):
		"""The full path of the track that is playing, paused or ready to play, or None."""
		return self.playlistFile(self.ask(CMD_PLAYLIST_POSITION))

	def loadFile(self, path, keepPlaylist=True):
		"""Makes a file the current track. With keepPlaylist it is found in the playlist, or added to the end of it if it
		isn't there. Without, the playlist is first emptied, so that the file is the only thing in it, unless the file
		is all that the playlist has already.
		Returns (worked, switched), where switched means another track is now current and needs to be played."""
		def same(other):
			return bool(other) and os.path.normcase(os.path.normpath(other)) == os.path.normcase(os.path.normpath(path))

		if not keepPlaylist and not (self.playlistLength() == 1 and same(self.playlistFile(0))):
			if "://" not in path and not os.path.isfile(path):
				return False, False  # nothing is emptied for a file that can't be loaded
			self.ask(CMD_CLEAR_PLAYLIST)
			if not winapi.send_text(self.mainWindow, CMD_PLAY_FILE_UNICODE, path):
				return False, False
			if self.playlistLength() < 1 or not same(self.playlistFile(0)):
				return False, False
			self.ask(CMD_SET_PLAYLIST_POSITION, 0)
			return True, True
		index = self.ask(CMD_PLAYLIST_POSITION)
		if index >= 0 and same(self.playlistFile(index)):
			return True, False
		found = None
		for position in range(self.playlistLength()):
			if same(self.playlistFile(position)):
				found = position
				break
		if found is None:
			if not winapi.send_text(self.mainWindow, CMD_PLAY_FILE_UNICODE, path):
				return False, False
			found = self.playlistLength() - 1
			if found < 0 or not same(self.playlistFile(found)):
				return False, False
		self.ask(CMD_SET_PLAYLIST_POSITION, found)
		return True, True

	def attemptWithPause(self, attempt):
		"""Runs attempt(), which uses Winamp's playback time and returns True if it worked.
		If it didn't work and playback is paused, Winamp may be refusing because of the pause. Playback is then resumed
		for an instant, attempt() is tried again, and playback is paused again."""
		self._lastJump = None
		if attempt():
			return True
		if self.ask(CMD_IS_PLAYING) != 3:
			return False
		self._shadow = None
		winUser.sendMessage(self.mainWindow, WM_COMMAND, WINAMP_PAUSE, 0)
		try:
			worked = attempt()
		finally:
			winUser.sendMessage(self.mainWindow, WM_COMMAND, WINAMP_PAUSE, 0)
		if worked and self._lastJump is not None:
			# Paused again, where Winamp may go on reporting the old position.
			self.rememberSeek(self._lastJump)
		return worked

	def isCurrentTrack(self, index):
		"""Whether a playlist item is the current track: the one that is playing, paused, or ready to be played."""
		return self.ask(CMD_PLAYLIST_POSITION) == index

	def volumePresetAbove(self):
		percent = self.getVolume() * 100.0 / VOLUME_MAX
		for preset in VOLUME_PRESETS:
			if preset > percent + 0.4:
				return preset
		return VOLUME_PRESETS[-1]

	def volumePresetBelow(self):
		percent = self.getVolume() * 100.0 / VOLUME_MAX
		for preset in reversed(VOLUME_PRESETS):
			if preset < percent - 0.4:
				return preset
		return VOLUME_PRESETS[0]

	def setVolumePercent(self, percent):
		self.setVolume(int(round(percent * VOLUME_MAX / 100.0)))

	# -- Winamp's windows -------------------------------------------------------------------------------------------------------

	def enlargePlaylist(self, window):
		"""Makes the playlist editor as tall as the screen allows, remembering how it was."""
		if self._playlistRestore is not None:
			return
		try:
			left, top, width, height = winapi.get_rect(window)
			area = winapi.work_area(window)
			if area is None:
				return
			self._playlistRestore = (window, left, top, width, height)
			winapi.move(window, left, area[1], width, area[3])
		except Exception:
			self._playlistRestore = None
			log.debugWarning("Winamp Access: could not enlarge the playlist editor", exc_info=True)

	def restorePlaylist(self):
		if self._playlistRestore is None:
			return
		window, left, top, width, height = self._playlistRestore
		self._playlistRestore = None
		try:
			if winapi.exists(window):
				winapi.move(window, left, top, width, height)
		except Exception:
			log.debugWarning("Winamp Access: could not restore the playlist editor", exc_info=True)

	def _libraryWindows(self):
		"""Winamp's Library window, if it is showing."""
		found = []
		for window in winapi.top_windows(self.processID):
			if winapi.class_name(window) in (WINAMP_CLASS, PLAYLIST_CLASS, EQUALIZER_CLASS):
				continue
			if "library" in winapi.text(window).lower():
				found.append(window)
		return found

	def closeLibrary(self):
		"""Hides Winamp's Library window, if it is showing, so that Control+Tab can't stop at it.
		Closing the window is not enough, as Winamp keeps it among its windows. Winamp's own Alt+L key, the same as the
		Library item in its menu, takes it out. That is sent only while Winamp is the active program, and only if the
		window is showing, so it can't switch the window on."""
		try:
			if not self._libraryWindows():
				return
			active = winapi.foreground_window()
			if (
				active and winapi.process_of(active) == self.processID
				and self._libraryToggles < LIBRARY_MAX_TOGGLES
				and self._libraryVerifyTimer is None
			):
				self._libraryToggles += 1
				KeyboardInputGesture.fromName("alt+l").send()
				self._libraryVerifyTimer = core.callLater(LIBRARY_VERIFY_DELAY, self._verifyLibraryHidden)
		except Exception:
			log.debugWarning("Winamp Access: could not hide the Library window", exc_info=True)

	def _verifyLibraryHidden(self):
		self._libraryVerifyTimer = None
		try:
			for window in self._libraryWindows():
				log.debug("Winamp Access: the Library window is still showing after Alt+L, closing it")
				winapi.close(window)
		except Exception:
			log.debugWarning("Winamp Access: could not close the Library window", exc_info=True)

	# -- writing to the developer -----------------------------------------------------------------------------------------------

	def openHelp(self):
		"""Opens the add-on's help in the web browser."""
		path = None
		try:
			path = addonHandler.getCodeAddon().getDocFilePath()
		except Exception:
			log.debugWarning("Winamp Access: could not find the help file", exc_info=True)
		if path and os.path.isfile(path):
			os.startfile(path)
		else:
			ui.message(_("The help file could not be found"))

	def writeEmail(self):
		title = _("Write EMail to Winamp Access Developer")
		address = mail.DEVELOPER_ADDRESS

		def answered(proceed):
			if not proceed:
				ui.message(_("E-mail send cancelled"))
				return
			copied = api.copyToClip(address)
			try:
				programs = mail.findMailPrograms()
			except Exception:
				log.debugWarning("Winamp Access: could not list the e-mail programs", exc_info=True)
				programs = []
			if not programs:
				self._offerGmail(copied)
				return

			def launch(command):
				try:
					mail.write(command)
				except mail.NoMailProgram:
					# Windows would only open a web browser, so the choice is put to the person in the Gmail question.
					self._offerGmail(copied)
					return
				if copied:
					# The e-mail program opening makes NVDA speak, so the news about the clipboard waits a moment.
					core.callLater(1500, lambda: ui.message(_clipboardNotice(address)))

			if len(programs) == 1:
				launch(programs[0][1])
				return
			dialog = wx.SingleChoiceDialog(
				gui.mainFrame, _("Choose the e-mail program to use:"), title, [name for name, command in programs]
			)

			def chosen(result):
				if result == wx.ID_OK:
					launch(programs[dialog.GetSelection()][1])
				else:
					ui.message(_("E-mail send cancelled"))

			gui.runScriptModalDialog(dialog, chosen)

		prompt.confirm(
			title,
			_("This command will allow you to send an E-mail to the Winamp Access developer, Yamuna Jivana Dasa. "
				"Are you sure? If you have more than one E-mail client installed on your system, you will be offered "
				"the choice of which one to use. Choose OK to proceed or Cancel to abort this action."),
			answered,
		)

	def _offerGmail(self, copied):
		"""With no e-mail program on the computer, says so and offers to write the message in Gmail in the browser."""
		message = _("No e-mail program was found on this computer.")
		if copied:
			message += " " + _clipboardNotice(mail.DEVELOPER_ADDRESS)
		message += " " + _("The subject to use is {subject}.").format(subject=mail.SUBJECT)
		message += " " + _("Would you like to open Gmail in your web browser to write the message?")
		dialog = wx.MessageDialog(
			gui.mainFrame, message, _("Write EMail to Winamp Access Developer"), wx.YES_NO | wx.ICON_QUESTION | wx.YES_DEFAULT
		)

		def answered(result):
			if result == wx.ID_YES:
				os.startfile(mail.gmailUrl())

		gui.runScriptModalDialog(dialog, answered)

	# -- track time ---------------------------------------------------------------------------------------------------------

	def trackPosition(self):
		"""Seconds played so far, or None if nothing is playing.
		While a track is paused Winamp goes on reporting the position where it was paused, however much it is sought,
		until it plays again. The position we sought to is used instead, for as long as nothing shows it is out of date."""
		shadow = self._currentShadow()
		if shadow is not None:
			return shadow / 1000.0
		milliseconds = self.ask(CMD_GET_OUTPUT_TIME, 0)
		return None if milliseconds < 0 else milliseconds / 1000.0

	def clearShadow(self):
		self._shadow = None

	def rememberSeek(self, milliseconds):
		"""Notes where a seek in a paused track went, as Winamp does not report that until the track plays."""
		self._shadow = None
		if self.ask(CMD_IS_PLAYING) != 3:
			return
		length = self.trackLengthMs()
		if length:
			milliseconds = min(milliseconds, length)
		reported = self.ask(CMD_GET_OUTPUT_TIME, 0)
		self._shadow = (max(0, int(milliseconds)), self.ask(CMD_PLAYLIST_POSITION), reported)

	def _currentShadow(self):
		"""The position we sought to in the paused track, or None if there isn't one, or it can no longer be trusted.
		It is dropped if the track is no longer paused, another track is current, or Winamp now reports something
		different from what it reported just after the seek, which means it has caught up or the track has played."""
		if self._shadow is None:
			return None
		milliseconds, playlistPosition, reported = self._shadow
		if (
			self.ask(CMD_IS_PLAYING) != 3
			or self.ask(CMD_PLAYLIST_POSITION) != playlistPosition
			or self.ask(CMD_GET_OUTPUT_TIME, 0) != reported
		):
			self._shadow = None
			return None
		return milliseconds

	def seekByKey(self, milliseconds):
		"""Keeps track of where Winamp's own seek keys go while a track is paused. Call before passing the key on."""
		position = self.trackPosition()
		if position is None or self.ask(CMD_IS_PLAYING) != 3:
			self._shadow = None
			return
		self.rememberSeek(position * 1000 + milliseconds)

	def trackLength(self):
		"""Length of the track in seconds, or None if it is not known."""
		seconds = self.ask(CMD_GET_OUTPUT_TIME, 1)
		return None if seconds < 0 else seconds

	def trackLengthMs(self):
		"""Length of the track in milliseconds, or None if it is not known."""
		milliseconds = self.ask(CMD_GET_OUTPUT_TIME, 2)
		if milliseconds <= 0:
			# Older versions of Winamp can only give the length in whole seconds.
			seconds = self.ask(CMD_GET_OUTPUT_TIME, 1)
			milliseconds = seconds * 1000 if seconds > 0 else None
		return milliseconds

	def jumpTo(self, milliseconds):
		"""Moves playback to the given time. Returns False if nothing is playing."""
		target = max(0, int(milliseconds))
		if self.ask(CMD_JUMP_TO_TIME, target) == -1:
			return False
		self._lastJump = target
		self.rememberSeek(target)  # does nothing unless the track is paused
		return True

	def askForSeconds(self, caption, prompt, current, onAccepted):
		"""Asks for a number of seconds in a dialog and passes the number to onAccepted."""
		dialog = wx.TextEntryDialog(gui.mainFrame, prompt, caption, str(current))

		def finished(result):
			if result != wx.ID_OK:
				return
			try:
				seconds = int(dialog.GetValue().strip())
				if seconds < 1:
					raise ValueError
			except ValueError:
				gui.messageBox(_("Please enter a whole number of seconds, 1 or more."), _("Error"), wx.OK | wx.ICON_ERROR)
				return
			onAccepted(seconds)

		gui.runScriptModalDialog(dialog, finished)

	# -- the playlist ---------------------------------------------------------------------------------------------------------

	def playlistLength(self):
		return max(0, self.ask(CMD_PLAYLIST_LENGTH))

	def selectedItems(self):
		"""The positions (counting from 0) of the selected playlist items, in order."""
		selected = []
		previous = -1
		total = self.playlistLength()
		while len(selected) <= total:
			following = self.ask(CMD_NEXT_SELECTED_ITEM, previous)
			if following < 0 or following <= previous:
				break
			selected.append(following)
			previous = following
		return selected

	def describePlaylistPosition(self):
		selected = self.selectedItems()
		if not selected:
			return _("No item selected")
		total = self.playlistLength()
		if len(selected) == 1:
			# Translators: Spoken after a playlist item is moved. For example "Position 3 of 20".
			return _("Position {position} of {total}").format(position=selected[0] + 1, total=total)
		# Translators: Spoken after several selected playlist items are moved.
		return _("{count} items selected, the first at position {position} of {total}").format(
			count=len(selected), position=selected[0] + 1, total=total
		)

	def sendKeySeries(self, keyName, count, onFinished):
		"""Presses a key the given number of times, a batch at a time, then calls onFinished."""
		self.cancelKeySeries()
		key = KeyboardInputGesture.fromName(keyName)
		remaining = [count]

		def sendBatch():
			self._keyTimer = None
			batch = min(KEY_BATCH_SIZE, remaining[0])
			for press in range(batch):
				key.send()
			remaining[0] -= batch
			if remaining[0] > 0:
				self._keyTimer = core.callLater(KEY_BATCH_PAUSE, sendBatch)
			else:
				onFinished()

		sendBatch()

	def cancelKeySeries(self):
		self._stopTimer(self._keyTimer)
		self._keyTimer = None

	# -- the equalizer ----------------------------------------------------------------------------------------------------------

	@staticmethod
	def eqSlot(target):
		"""Winamp's number for a band (1 to 10) or for the preamp."""
		return EQ_PREAMP_SLOT if target == PREAMP else target - 1

	def readEq(self, slot):
		"""Reads one equalizer value: 0 to 63 for a band or the preamp, 0 or 1 for off or on. None if unavailable."""
		value = self.ask(CMD_EQUALIZER_GET, slot)
		return None if value < 0 else value

	def writeEq(self, slot, value):
		self._eqSeen.pop(slot, None)
		# Winamp wants to be told which value is meant before it is given the new one.
		self.ask(CMD_EQUALIZER_GET, slot)
		self.ask(CMD_EQUALIZER_SET, value)

	def describeEq(self, target):
		"""The level of a band (1 to 10) or the preamp, as spoken text."""
		value = self.readEq(self.eqSlot(target))
		if target == PREAMP:
			if value is None:
				return _("Preamp is unavailable")
			# Translators: {level} is a level in decibels such as "1.6" or "-4.8".
			return _("Preamp is {level}").format(level=describeEqLevel(value))
		if value is None:
			return _("Band {band} is unavailable").format(band=target)
		# Translators: {level} is a level in decibels such as "1.6" or "-4.8".
		return _("Band {band} is {level}").format(band=target, level=describeEqLevel(value))

	def describeEqState(self):
		value = self.readEq(EQ_ENABLED_SLOT)
		if value is None:
			return _("Equalizer state is unavailable")
		return _("Equalizer is On") if value else _("Equalizer is Off")

	def adjustEq(self, gesture, target, raising):
		"""Lets Winamp raise or lower a band or the preamp with its own key, then speaks the new level.
		Winamp wraps a value round when it is pushed past an end. That is undone, leaving the value at the end."""
		self.cancelQuestion()
		slot = self.eqSlot(target)
		edge = EQ_TOP if raising else EQ_BOTTOM
		before = self.readEq(slot)
		if before is not None and self._jumped(self._eqSeen, slot, before, EQ_WRAP_JUMP):
			# A held key made Winamp wrap round between two presses.
			self.writeEq(slot, edge)
			before = edge
		self._remember(self._eqSeen, slot, before)
		if before == edge:
			self._feedback.pop(("eq", slot), None)
			if self.speaksEqualizer():
				ui.message(self.describeEq(target))
			return
		gesture.send()

		def speak():
			after = self.readEq(slot)
			if before is not None and after is not None and abs(after - before) > EQ_WRAP_JUMP:
				self.writeEq(slot, edge)
				after = edge
			self._remember(self._eqSeen, slot, after)
			return self.describeEq(target) if self.speaksEqualizer() else ""

		self.queueFeedback(("eq", slot), speak)

	def _beginQuestion(self, question, windowClass, text):
		"""Keeps a question waiting for Enter or Escape, for a while, and speaks it."""
		self._question = question
		self._questionClass = windowClass
		self._questionTimer = core.callLater(EQ_CONFIRM_TIMEOUT, self._questionExpired)
		ui.message(text)

	def askEqQuestion(self, target, change):
		"""Asks whether to go ahead with a change to a band (target 1 to 10) or the preamp.
		Nothing happens until Enter is pressed. If the settings say that no confirmation is wanted, it just happens."""
		self.cancelQuestion()
		if not settings.get("confirmAggressive"):
			self.applyEqChange(target, change)
			return
		subject = _("the preamp") if target == PREAMP else _("Band {band}").format(band=target)
		if change == "flat":
			# Translators: Asked before a band or the preamp is set to 0. {subject} is for example "Band 4" or "the preamp".
			text = _("This will flatten {subject}. Are you sure? Enter = proceed, Escape = cancel.")
		elif change == "maximum":
			# Translators: Asked before a band or the preamp is set to its highest level.
			text = _("This will set {subject} to its maximum. Are you sure? Enter = proceed, Escape = cancel.")
		else:
			# Translators: Asked before a band or the preamp is set to its lowest level.
			text = _("This will set {subject} to its minimum. Are you sure? Enter = proceed, Escape = cancel.")
		self._beginQuestion((target, change), EQUALIZER_CLASS, text.format(subject=subject))

	def askVolumeQuestion(self, change, windowClass):
		"""Asks whether to go ahead with setting the volume to its maximum ("maximum") or to mute ("mute").
		Nothing happens until Enter is pressed. If the volume is already there, or the settings say that no confirmation
		is wanted, it just happens."""
		self.cancelQuestion()
		already = self.getVolume() == (VOLUME_MAX if change == "maximum" else 0)
		if already or not settings.get("confirmAggressive"):
			self.applyVolumeChange(change)
			return
		if change == "maximum":
			# Translators: Asked before the volume is set to its highest level.
			text = _("This will set the volume to its maximum. Are you sure? Enter = proceed, Escape = cancel.")
		else:
			# Translators: Asked before the volume is muted.
			text = _("This will mute the volume. Are you sure? Enter = proceed, Escape = cancel.")
		self._beginQuestion((VOLUME_QUESTION, change), windowClass, text)

	def answerQuestion(self, proceed):
		"""Handles Enter (proceed=True) and Escape (proceed=False) for a question about the volume, a band or the preamp.
		Returns False if no question was waiting, so that the key can be passed on to Winamp."""
		if self._question is None:
			return False
		target, change = self._question
		self.cancelQuestion()
		if not proceed:
			ui.message(_("Not changed"))
			return True
		if target == VOLUME_QUESTION:
			self.applyVolumeChange(change)
		else:
			self.applyEqChange(target, change)
		return True

	def applyEqChange(self, target, change):
		"""Sets a band or the preamp to its maximum, its minimum or flat, and says what it is now."""
		self.writeEq(self.eqSlot(target), EQ_CHANGES[change])
		if not self.speaksEqualizer():
			return
		if change == "maximum":
			outcome = _("Maximum")
		elif change == "minimum":
			outcome = _("Minimum")
		else:
			outcome = _("Flat")
		ui.message("%s. %s" % (self.describeEq(target), outcome))

	def applyVolumeChange(self, change):
		"""Sets the volume to its maximum or to mute, and says so unless the settings keep volume reports silent."""
		self.setVolume(VOLUME_MAX if change == "maximum" else 0)
		if self.speaksVolumePanning():
			ui.message(_("Volume Max") if change == "maximum" else _("Volume Mute"))

	def cancelQuestion(self):
		"""Drops a waiting question without saying anything. Nothing is changed."""
		self._question = None
		self._stopTimer(self._questionTimer)
		self._questionTimer = None

	def _questionExpired(self):
		self._questionTimer = None
		if self._question is not None:
			self._question = None
			ui.message(_("No answer. Not changed"))


# ----------------------------------------------------------------------------------------------------------------------
# What Winamp's windows do
# ----------------------------------------------------------------------------------------------------------------------

def _nativeGestures(scope):
	return {"kb:" + key: "native" + name for where, key, name, help, changes in NATIVE_KEYS if where == scope}


def _panPresetGestures():
	gestures = {"kb:control+alt+%s" % key: "pan" + name for key, name, position, spoken, help in PAN_PRESETS}
	# NVDA may know the semicolon key by either of these names.
	gestures["kb:control+alt+semicolon"] = "panHardRight"
	return gestures


class WinampObject(IAccessible):
	"""What every Winamp window has. The panning presets are added below."""

	scriptCategory = _("Winamp Access")

	__gestures = dict(_panPresetGestures(), **_nativeGestures("all"))

	@script(
		description=_("Toggles between Winamp's main window, playlist editor and graphic equalizer"),
		gesture="kb:control+tab"
	)
	def script_cycleWindows(self, gesture):
		# Winamp changes window itself. Each window announces itself when it becomes active.
		gesture.send()

	@script(description=_("Play or pause"), gesture="kb:space")
	def script_playPause(self, gesture):
		self.appModule.togglePlayback()

	@script(description=_("Opens the Winamp Access settings"), gesture="kb:control+f12")
	def script_openSettings(self, gesture):
		dialog = settings.SettingsDialog(gui.mainFrame)
		gui.runScriptModalDialog(dialog, lambda result: dialog.Destroy())

	@script(description=_("Opens the Winamp Access help in your web browser"), gestures=("kb:shift+/", "kb:?"))
	def script_openHelp(self, gesture):
		self.appModule.openHelp()

	@script(description=_("Winamp Access Bookmarks manager"), gesture="kb:control+shift+b")
	def script_bookmarks(self, gesture):
		bookmarks.openManager(self.appModule)

	# Writing to the developer. Alt+Enter is not used by Winamp, the equalizer's keys or NVDA, so it works in every window.

	@script(description=_("Write EMail to Winamp Access Developer"), gesture="kb:alt+enter")
	def script_writeEmail(self, gesture):
		self.appModule.writeEmail()


class VolumeKeys(WinampObject):
	"""Volume keys for the windows where Winamp's Up and Down arrows change the volume."""

	def _spokenVolume(self, text):
		if self.appModule.speaksVolumePanning():
			ui.message(text)

	def _setVolumePreset(self, percent):
		self.appModule.cancelQuestion()
		self.appModule.setVolumePercent(percent)
		self._spokenVolume(describeVolume(int(round(percent * VOLUME_MAX / 100.0))))

	def _passVolumeKey(self, gesture):
		# Winamp changes the volume itself. Speak what it ends up at.
		self.appModule.cancelQuestion()
		gesture.send()
		appModule = self.appModule
		if appModule.speaksVolumePanning():
			appModule.queueFeedback("volume", lambda: describeVolume(appModule.getVolume()))

	@script(description=_("Raises the volume and speaks it"), gesture="kb:upArrow")
	def script_volumeUp(self, gesture):
		self._passVolumeKey(gesture)

	@script(description=_("Lowers the volume and speaks it"), gesture="kb:downArrow")
	def script_volumeDown(self, gesture):
		self._passVolumeKey(gesture)

	@script(description=_("Sets the volume to maximum, after confirmation"), gesture="kb:home")
	def script_volumeMax(self, gesture):
		self.appModule.askVolumeQuestion("maximum", self.windowClassName)

	@script(description=_("Sets the volume to mute, after confirmation"), gesture="kb:end")
	def script_volumeMute(self, gesture):
		self.appModule.askVolumeQuestion("mute", self.windowClassName)

	@script(description=_("Raises the volume to the next preset: mute, 20, 40, 60, 80 or 100 percent"), gesture="kb:pageUp")
	def script_volumePresetUp(self, gesture):
		self._setVolumePreset(self.appModule.volumePresetAbove())

	@script(description=_("Lowers the volume to the next preset: 100, 80, 60, 40, 20 percent or mute"), gesture="kb:pageDown")
	def script_volumePresetDown(self, gesture):
		self._setVolumePreset(self.appModule.volumePresetBelow())

	@script(description=_("Sets the volume to the 50 percent preset"), gesture="kb:alt+home")
	def script_volumeHalf(self, gesture):
		self._setVolumePreset(VOLUME_HALF)

	# Enter and Escape answer a question about the volume, or about an equalizer band or the preamp. When nothing is
	# waiting for an answer they go to Winamp as usual.

	@script(
		description=_("Goes ahead with a change that is waiting for confirmation"),
		gestures=("kb:enter", "kb:numpadEnter"),
	)
	def script_execute(self, gesture):
		if not self.appModule.answerQuestion(True):
			gesture.send()

	@script(description=_("Cancels a change that is waiting for confirmation"), gesture="kb:escape")
	def script_cancel(self, gesture):
		if not self.appModule.answerQuestion(False):
			gesture.send()


class CommonControls(WinampObject):
	"""What the main window and the playlist editor have in common."""

	__gestures = _nativeGestures("common")

	# Spoken when the window becomes active, for example when cycling through Winamp's windows with Control+Tab.
	windowName = ""

	def event_gainFocus(self):
		if self.windowName:
			ui.message(self.windowName)
		super().event_gainFocus()

	# Playback modes. Winamp toggles them itself, so what it ends up with is spoken.

	@script(description=_("Toggles shuffle and speaks the new state"), gesture="kb:s")
	def script_shuffle(self, gesture):
		gesture.send()
		appModule = self.appModule
		appModule.queueFeedback(
			"shuffle", lambda: _("Shuffle is On") if appModule.isShuffleOn() else _("Shuffle is Off")
		)

	@script(description=_("Toggles repeat and speaks the new state"), gesture="kb:r")
	def script_repeat(self, gesture):
		gesture.send()
		appModule = self.appModule
		appModule.queueFeedback(
			"repeat", lambda: _("Repeat is On") if appModule.isRepeatOn() else _("Repeat is Off")
		)

	# Panning

	@script(description=_("Pans left and speaks the position"), gesture="kb:shift+leftArrow")
	def script_panLeft(self, gesture):
		pan = self.appModule.movePanning(-PAN_STEP)
		if self.appModule.speaksVolumePanning():
			ui.message(describePanning(pan))

	@script(description=_("Pans right and speaks the position"), gesture="kb:shift+rightArrow")
	def script_panRight(self, gesture):
		pan = self.appModule.movePanning(PAN_STEP)
		if self.appModule.speaksVolumePanning():
			ui.message(describePanning(pan))

	# Track time

	@script(description=_("Speaks the length of the track"), gesture="kb:control+shift+t")
	def script_trackLength(self, gesture):
		length = self.appModule.trackLength()
		ui.message(_("No time information") if length is None else describeDuration(length))

	@script(description=_("Speaks how much of the track has played"), gesture="kb:control+shift+e")
	def script_trackElapsed(self, gesture):
		position = self.appModule.trackPosition()
		ui.message(_("No time information") if position is None else describeDuration(int(position)))

	@script(description=_("Speaks how much of the track is left"), gesture="kb:control+shift+r")
	def script_trackRemaining(self, gesture):
		position = self.appModule.trackPosition()
		length = self.appModule.trackLength()
		if position is None or length is None:
			ui.message(_("No time information"))
		else:
			# Whole seconds played and whole seconds left come from the same rounded-down position, so that together they
			# are always the length that is spoken for the track.
			ui.message(describeDuration(max(0, length - int(position))))

	@script(description=_("Speaks how far into the track you are, as a percentage"), gesture="kb:control+shift+p")
	def script_trackPercent(self, gesture):
		position = self.appModule.trackPosition()
		length = self.appModule.trackLength()
		if position is None or not length:
			ui.message(_("No time information"))
		else:
			ui.message("%d%%" % int(position * 100 / length))

	# Jumping. These work while playing and while paused.

	@script(
		description=_(
			"Winamp's own Jump to command. After pressing this command, type in the time value in minutes:seconds and "
			"press enter."
		),
		gesture="kb:control+j"
	)
	def script_jumpToTime(self, gesture):
		gesture.send()

	def _jumpBy(self, direction):
		appModule = self.appModule

		def attempt():
			position = appModule.trackPosition()
			return position is not None and appModule.jumpTo((position + direction * appModule.jumpSeconds) * 1000)

		if not appModule.attemptWithPause(attempt):
			ui.message(_("Not playing"))

	@script(description=_("Jumps forward in the track by the jump time"), gesture="kb:control+rightArrow")
	def script_jumpForward(self, gesture):
		self._jumpBy(1)

	@script(description=_("Jumps back in the track by the jump time"), gesture="kb:control+leftArrow")
	def script_jumpBack(self, gesture):
		self._jumpBy(-1)

	@script(description=_("Sets how many seconds the jump forward and jump back commands move by"), gesture="kb:shift+j")
	def script_setJumpTime(self, gesture):
		appModule = self.appModule

		def accepted(seconds):
			appModule.jumpSeconds = seconds
			ui.message(_("Jump time set to {seconds} seconds").format(seconds=seconds))

		appModule.askForSeconds(
			_("Set custom seek time"),
			_("Set custom seek time in seconds, used by Control Left and Control Right."),
			appModule.jumpSeconds, accepted,
		)

	@script(description=_("Jumps to the review time before the end of the track, to preview how it finishes"), gesture="kb:shift+r")
	def script_reviewEnd(self, gesture):
		appModule = self.appModule
		seconds = appModule.reviewSeconds
		tooShort = []

		def attempt():
			lengthMs = appModule.trackLengthMs()
			if lengthMs is None:
				return False
			if lengthMs < seconds * 1000:
				tooShort.append(True)
				return True
			return appModule.jumpTo(lengthMs - seconds * 1000)

		if not appModule.attemptWithPause(attempt):
			ui.message(_("Not playing"))
		elif tooShort:
			ui.message(_("Media is shorter than {seconds} seconds").format(seconds=seconds))

	@script(description=_("Sets the number of seconds to be used by the Shift R near end of track review command"), gesture="kb:control+r")
	def script_setReviewTime(self, gesture):
		appModule = self.appModule

		def accepted(seconds):
			appModule.reviewSeconds = seconds
			ui.message(_("Review time set to {seconds} seconds").format(seconds=seconds))

		appModule.askForSeconds(
			_("Set review time"), _("Set review time to end of track."), appModule.reviewSeconds, accepted,
		)


class MainWindow(VolumeKeys, CommonControls):

	windowName = _("Main window")

	__gestures = dict(_nativeGestures("main"), **{"kb:leftArrow": "nativeSeekBack", "kb:rightArrow": "nativeSeekForward"})

	# Winamp's own seek keys. While a track is paused Winamp doesn't report where they take it, so that is kept track of.

	def script_nativeSeekBack(self, gesture):
		self.appModule.seekByKey(-NATIVE_SEEK_MS)
		gesture.send()
	script_nativeSeekBack.__doc__ = _("Seek left 5 seconds")

	def script_nativeSeekForward(self, gesture):
		self.appModule.seekByKey(NATIVE_SEEK_MS)
		gesture.send()
	script_nativeSeekForward.__doc__ = _("Seek right 5 seconds")

	def event_nameChange(self):
		# The title changes all the time as tracks change. It is not worth announcing.
		pass

	# The tempo control, which uses the Bookamp DSP plugin. These keys belong to the main window only.

	@script(description=_("Activate tempo control"), gesture="kb:shift+upArrow")
	def script_tempoActivate(self, gesture):
		self.appModule.speed.activate()

	@script(description=_("Deactivate tempo control"), gesture="kb:shift+downArrow")
	def script_tempoDeactivate(self, gesture):
		self.appModule.speed.deactivate()


class PlaylistEditor(CommonControls):

	windowName = _("Playlist editor")

	def _get_role(self):
		try:
			return controlTypes.Role.LISTITEM
		except AttributeError:
			return controlTypes.ROLE_LISTITEM

	def entryText(self, index):
		"""A playlist item as "position. title, length"."""
		info = PlaylistEntryInfo()
		info.index = index
		size = sizeof(info)
		inWinamp = winKernel.virtualAllocEx(self.processHandle, None, size, winKernel.MEM_COMMIT, winKernel.PAGE_READWRITE)
		try:
			winKernel.writeProcessMemory(self.processHandle, inWinamp, byref(info), size, None)
			winUser.sendMessage(self.windowHandle, WINAMP_MESSAGE, CMD_PLAYLIST_ENTRY_INFO, inWinamp)
			winKernel.readProcessMemory(self.processHandle, inWinamp, byref(info), size, None)
		finally:
			winKernel.virtualFreeEx(self.processHandle, inWinamp, 0, winKernel.MEM_RELEASE)
		text = "%d. %s" % (index + 1, info.title)
		if info.length:
			text += ", " + info.length
		return text

	def _get_name(self):
		"""The selected item. When several are selected, the first."""
		first = self.appModule.ask(CMD_NEXT_SELECTED_ITEM, -1)
		if first < 0:
			return None
		text = self.entryText(first)
		if self.appModule.isCurrentTrack(first):
			text = "%s, %s" % (_("Current track"), text)
		return text

	def event_nameChange(self):
		# Unlike the main window, a changing name here means the selected item changed, which is worth announcing.
		IAccessible.event_nameChange(self)

	# Moving through the list. Winamp moves the selection. Once it has landed, the new item is spoken, once.

	# Moving through the list. Winamp moves the selection. Once it has landed, the new item is spoken, once.

	@script(
		description=_("Moves through the playlist and speaks the selected item"),
		gestures=("kb:upArrow", "kb:downArrow"),
	)
	def script_browse(self, gesture):
		appModule = self.appModule
		before = appModule.selectedItems()
		gesture.send()
		appModule.whenLanded(before, lambda after: self._speakItem())

	def _speakItem(self):
		try:
			reason = controlTypes.OutputReason.FOCUS
		except AttributeError:
			reason = controlTypes.REASON_FOCUS
		self.invalidateCache()  # so that the item now selected is spoken, and not one remembered from before
		speech.cancelSpeech()
		speech.speakObject(self, reason=reason)

	# Selecting. Whether items were selected or unselected is spoken, with the item that was reached and then how many
	# items are selected.

	def _speakSelectionChange(self, before, after, direction):
		"""Says Selected or Unselected and the item, then how many are selected. direction is 1 when the key moved down
		the list, -1 when it moved up."""
		added = sorted(set(after) - set(before))
		removed = sorted(set(before) - set(after))
		if added:
			reached = added[0] if direction < 0 else added[-1]
			parts = [_("Selected"), self.entryText(reached)]
		elif len(removed) == 1:
			parts = [_("Unselected"), self.entryText(removed[0])]
		elif removed:
			parts = [_("Unselected"), _("{count} items").format(count=len(removed))]
		else:
			parts = [_("Selection unchanged")]
		# Translators: Spoken after a selection change. {count} is how many playlist items are now selected.
		parts += [BreakCommand(COUNT_PAUSE), _("{count} selected").format(count=len(after))]
		speech.cancelSpeech()
		speech.speak(parts)

	@script(
		description=_("Extends or shrinks the selection and speaks the item added or removed"),
		gestures=("kb:shift+upArrow", "kb:shift+downArrow"),
	)
	def script_extendSelection(self, gesture):
		appModule = self.appModule
		before = appModule.selectedItems()
		direction = -1 if getattr(gesture, "mainKeyName", "") == "upArrow" else 1
		gesture.send()
		appModule.whenLanded(before, lambda after: self._speakSelectionChange(before, after, direction))

	@script(description=_("Selects every item in the playlist"), gesture="kb:control+a")
	def script_selectAll(self, gesture):
		appModule = self.appModule
		before = appModule.selectedItems()
		gesture.send()

		def landed(after):
			speech.cancelSpeech()
			speech.speak([_("{count} selected").format(count=len(after))])

		appModule.whenLanded(before, landed)

	# Moving the selected items within the playlist. Winamp itself moves items one place with Alt+Up and Alt+Down.

	def _reportMove(self):
		ui.message(self.appModule.describePlaylistPosition())

	@script(description=_("Moves the selected item up one place and speaks its new position"), gesture="kb:alt+upArrow")
	def script_moveUp(self, gesture):
		appModule = self.appModule
		selected = appModule.selectedItems()
		if not selected:
			ui.message(_("No item selected"))
		elif selected[0] == 0:
			ui.message("%s. %s" % (_("Already first"), appModule.describePlaylistPosition()))
		else:
			gesture.send()
			appModule.whenSettled(lambda: appModule.selectedItems() != selected, self._reportMove)

	@script(description=_("Moves the selected item down one place and speaks its new position"), gesture="kb:alt+downArrow")
	def script_moveDown(self, gesture):
		appModule = self.appModule
		selected = appModule.selectedItems()
		if not selected:
			ui.message(_("No item selected"))
		elif selected[-1] >= appModule.playlistLength() - 1:
			ui.message("%s. %s" % (_("Already last"), appModule.describePlaylistPosition()))
		else:
			gesture.send()
			appModule.whenSettled(lambda: appModule.selectedItems() != selected, self._reportMove)

	@script(description=_("Moves the selected item to the start of the playlist"), gesture="kb:alt+home")
	def script_moveToStart(self, gesture):
		appModule = self.appModule
		selected = appModule.selectedItems()
		if not selected:
			ui.message(_("No item selected"))
		elif selected[0] == 0:
			ui.message("%s. %s" % (_("Already first"), appModule.describePlaylistPosition()))
		else:
			def atStart():
				now = appModule.selectedItems()
				return bool(now) and now[0] == 0

			appModule.sendKeySeries(
				"alt+upArrow", selected[0], lambda: appModule.whenSettled(atStart, self._reportMove)
			)

	@script(description=_("Moves the selected item to the end of the playlist"), gesture="kb:alt+end")
	def script_moveToEnd(self, gesture):
		appModule = self.appModule
		selected = appModule.selectedItems()
		if not selected:
			ui.message(_("No item selected"))
			return
		places = appModule.playlistLength() - 1 - selected[-1]
		if places <= 0:
			ui.message("%s. %s" % (_("Already last"), appModule.describePlaylistPosition()))
		else:
			def atEnd():
				now = appModule.selectedItems()
				return bool(now) and now[-1] == appModule.playlistLength() - 1

			appModule.sendKeySeries(
				"alt+downArrow", places, lambda: appModule.whenSettled(atEnd, self._reportMove)
			)


def _equalizerGestures():
	gestures = {
		"kb:`": "raisePreamp",
		"kb:tab": "lowerPreamp",
		"kb:shift+`": "maximumPreamp",
		"kb:shift+tab": "minimumPreamp",
		"kb:alt+`": "flattenPreamp",
		"kb:control+shift+`": "speakPreamp",
		"kb:n": "toggleEqualizer",
	}
	for index in range(EQ_BANDS):
		band = index + 1
		raiseKey, lowerKey = EQ_RAISE_KEYS[index], EQ_LOWER_KEYS[index]
		gestures["kb:%s" % raiseKey] = "raiseBand%d" % band
		gestures["kb:%s" % lowerKey] = "lowerBand%d" % band
		gestures["kb:shift+%s" % raiseKey] = "maximumBand%d" % band
		gestures["kb:shift+%s" % lowerKey] = "minimumBand%d" % band
		gestures["kb:alt+%s" % raiseKey] = "flattenBand%d" % band
		gestures["kb:control+shift+%s" % raiseKey] = "speakBand%d" % band
		gestures["kb:control+shift+%s" % lowerKey] = "frequencyBand%d" % band
	return gestures


class Equalizer(VolumeKeys):
	"""Winamp's equalizer window. The scripts for the ten bands are added below the class."""

	__gestures = _equalizerGestures()

	def event_nameChange(self):
		pass

	# Winamp pans with the Left and Right arrows in this window.

	@script(description=_("Pans left and speaks the position"), gesture="kb:leftArrow")
	def script_panLeft(self, gesture):
		self.appModule.passPanningKey(gesture, False)

	@script(description=_("Pans right and speaks the position"), gesture="kb:rightArrow")
	def script_panRight(self, gesture):
		self.appModule.passPanningKey(gesture, True)

	def script_toggleEqualizer(self, gesture):
		appModule = self.appModule
		appModule.cancelQuestion()
		gesture.send()
		if appModule.speaksEqualizer():
			appModule.queueFeedback("equalizerState", appModule.describeEqState)
	script_toggleEqualizer.__doc__ = _("Toggles the equalizer on or off and speaks the new state")

	def script_raisePreamp(self, gesture):
		self.appModule.adjustEq(gesture, PREAMP, True)
	script_raisePreamp.__doc__ = _("Raises the equalizer preamp and speaks its level")

	def script_lowerPreamp(self, gesture):
		self.appModule.adjustEq(gesture, PREAMP, False)
	script_lowerPreamp.__doc__ = _("Lowers the equalizer preamp and speaks its level")

	def script_maximumPreamp(self, gesture):
		self.appModule.askEqQuestion(PREAMP, "maximum")
	script_maximumPreamp.__doc__ = _("Sets the equalizer preamp to its maximum, after confirmation")

	def script_minimumPreamp(self, gesture):
		self.appModule.askEqQuestion(PREAMP, "minimum")
	script_minimumPreamp.__doc__ = _("Sets the equalizer preamp to its minimum, after confirmation")

	def script_flattenPreamp(self, gesture):
		self.appModule.askEqQuestion(PREAMP, "flat")
	script_flattenPreamp.__doc__ = _("Sets the equalizer preamp to 0, after confirmation")

	def script_speakPreamp(self, gesture):
		ui.message("%s. %s" % (self.appModule.describeEq(PREAMP), _("Not changed")))
	script_speakPreamp.__doc__ = _("Speaks the level of the equalizer preamp without changing it")


def _addPanPresetScripts(cls):
	def make(position, spoken):
		def function(self, gesture):
			self.appModule.setPanning(position)
			if self.appModule.speaksVolumePanning():
				ui.message(spoken)
		return function

	for key, name, position, spoken, help in PAN_PRESETS:
		function = make(position, spoken)
		function.__name__ = "script_pan" + name
		function.__doc__ = help
		setattr(cls, "script_pan" + name, function)


def _addBandScripts(cls):
	def add(name, description, function):
		function.__name__ = "script_" + name
		function.__doc__ = description
		setattr(cls, "script_" + name, function)

	def makeAdjust(band, raising):
		def function(self, gesture):
			self.appModule.adjustEq(gesture, band, raising)
		return function

	def makeAsk(band, change):
		def function(self, gesture):
			self.appModule.askEqQuestion(band, change)
		return function

	def makeSpeakLevel(band):
		def function(self, gesture):
			ui.message("%s. %s" % (self.appModule.describeEq(band), _("Not changed")))
		return function

	def makeSpeakFrequency(band):
		def function(self, gesture):
			# Translators: {frequency} is the frequency of the band, for example "320 Hz".
			ui.message(_("Band {band}, {frequency}").format(
				band=band, frequency=describeFrequency(EQ_FREQUENCIES[band - 1])
			))
		return function

	for index in range(EQ_BANDS):
		band = index + 1
		add("raiseBand%d" % band, _("Raises equalizer band %d and speaks its level") % band, makeAdjust(band, True))
		add("lowerBand%d" % band, _("Lowers equalizer band %d and speaks its level") % band, makeAdjust(band, False))
		add("maximumBand%d" % band, _("Sets equalizer band %d to its maximum, after confirmation") % band, makeAsk(band, "maximum"))
		add("minimumBand%d" % band, _("Sets equalizer band %d to its minimum, after confirmation") % band, makeAsk(band, "minimum"))
		add("flattenBand%d" % band, _("Sets equalizer band %d to 0, after confirmation") % band, makeAsk(band, "flat"))
		add("speakBand%d" % band, _("Speaks the level of equalizer band %d without changing it") % band, makeSpeakLevel(band))
		add("frequencyBand%d" % band, _("Speaks the frequency of equalizer band %d") % band, makeSpeakFrequency(band))


def _bookampGestures():
	gestures = {"kb:shift+/": "presetHelp", "kb:?": "presetHelp"}
	for number, percent in speed.PRESETS:
		gestures["kb:%d" % number] = "preset%d" % number
	return gestures


class BookampWindow(IAccessible):
	"""The controls in Bookamp's window. The keys 1 to 8 move its Tempo slider to a set speed, and ? says what they are.
	These keys do nothing in any other window. The scripts for the numbers are added below the class."""

	scriptCategory = _("Winamp Access")

	__gestures = _bookampGestures()

	def script_presetHelp(self, gesture):
		# The question mark is a request for help, so this is spoken whatever the settings say.
		ui.message(speed.PRESETS_HELP)
	script_presetHelp.__doc__ = _("Speaks what the tempo presets are")

	# While a preset is being set, the slider moves in small steps and NVDA would speak each one. The add-on's own
	# announcement, made once the slider has settled, replaces that.

	def _heldBack(self, name):
		if self.appModule.speed.presetQuiet():
			return True
		handler = getattr(super(), name, None)
		if handler is not None:
			handler()
		return False

	def event_valueChange(self):
		self._heldBack("event_valueChange")

	def event_nameChange(self):
		self._heldBack("event_nameChange")

	def event_stateChange(self):
		self._heldBack("event_stateChange")

	def event_textChange(self):
		self._heldBack("event_textChange")


def _addBookampPresetScripts(cls):
	def make(percent):
		def function(self, gesture):
			window = winapi.root_window(self.windowHandle)
			if window:
				self.appModule.speed.applyPreset(window, percent)
		return function

	for number, percent in speed.PRESETS:
		function = make(percent)
		function.__name__ = "script_preset%d" % number
		function.__doc__ = _("Sets the tempo to {speed}").format(speed=speed.describePreset(percent))
		setattr(cls, "script_preset%d" % number, function)


def _addNativeScripts(cls, scope):
	def make(changes):
		def function(self, gesture):
			if changes:
				self.appModule.clearShadow()
			gesture.send()
		return function

	for where, key, name, help, changes in NATIVE_KEYS:
		if where == scope:
			function = make(changes)
			function.__name__ = "script_native" + name
			function.__doc__ = _(help)
			setattr(cls, "script_native" + name, function)


_addNativeScripts(WinampObject, "all")
_addNativeScripts(CommonControls, "common")
_addNativeScripts(MainWindow, "main")
_addBookampPresetScripts(BookampWindow)
_addPanPresetScripts(WinampObject)
_addBandScripts(Equalizer)

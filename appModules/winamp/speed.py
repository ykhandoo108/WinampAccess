# Winamp Access: the tempo control, which changes playback speed without a change of pitch, using the Bookamp DSP plugin.
# Copyright (C) 2026 Yamuna Jivana Dasa <ykhandoo@gmail.com>
# This file is covered by the GNU General Public License, version 2 (GPL-2.0).
# See the LICENSE file at https://github.com/ykhandoo108/WinampAccess for the full text.
#
# Activating it opens Winamp's Preferences at the DSP page, chooses Bookamp there, opens Bookamp's own window, makes sure
# Bookamp is switched on and set to the SoundTouch algorithm, and puts the keyboard focus on its Tempo slider, which the
# user then operates. When the user closes Bookamp's window, Preferences is put back on its Output page and closed.
# Deactivating it chooses no DSP plugin in Preferences, puts Preferences back on its Output page and closes it.
# In Bookamp's window, the keys 1 to 8 move the Tempo slider to a set speed.
#
# This is done step by step without holding NVDA up. The controls are found by their kind and their text, because
# Bookamp's window has no fixed identifiers. If a step can't be done, everything that was opened is closed again and the
# details are written to the NVDA log. No keys are pressed on the user's behalf.
# While the windows are being worked through, NVDA's speech is switched off, so that the user isn't read the name of every
# window that opens and closes. It is always switched back on, just before the result is spoken. The message that says to
# please wait is spoken first and the work starts at once, so that it goes on while the message is being spoken.

import math
import os
import re
import time

import addonHandler
import core
import gui
import speech
import ui
import wx
from logHandler import log

from . import settings, winapi as W

addonHandler.initTranslation()

PLUGIN_FILE = "dsp_bookamp.dll"
DOWNLOAD_URL = "https://github.com/michaldziwisz/bookamp/releases/latest"

WM_COMMAND = 0x0111
WINAMP_PREFERENCES = 40012  # Winamp's own command for opening its Preferences

# The speeds that the keys 1 to 8 set in Bookamp's window, in percent of normal speed.
PRESETS = ((1, 50), (2, 75), (3, 85), (4, 100), (5, 125), (6, 150), (7, 175), (8, 200))
# Bookamp's slider can't show every speed exactly. For these presets the speeds in the list are accepted as well, as
# the same preset: the slider can't be made to stop at 2,00x, and ends up at 2,01x.
PRESET_ALSO = {200: (201,)}
MIN_PERCENT, MAX_PERCENT = 50, 800  # Bookamp's tempo goes from 0.5x to 8.0x
NEUTRAL_TEMPO, TEMPO_RANGE = 0.5, 16.0  # the slider runs from 0.5x to 8.0x, which is 16 times as fast, in even ratios
MAX_TRIES = 12  # how many times the slider is nudged to reach a speed

TICK = 100  # ms between looks at the windows
STEP_TIMEOUT = 8000  # ms a step may take before it counts as failed
PAUSE = 0.6  # seconds to let Winamp and Bookamp react after a choice
HEAD_START = 0.0  # seconds to let "Please wait" be spoken before the windows start to open. Raise it if it gets cut off.
MUTE_LIMIT = 60000  # ms after which speech is switched back on whatever happens, in case a run goes wrong
PRESET_STEP_QUIET = 0.8  # seconds that the slider's own speech is held back after each step of setting a preset
PRESET_SETTLE = 0.35  # seconds after the last step before the slider has settled and the preset is announced
ANNOUNCE_DELAY = 900  # ms before the help is spoken after the Tempo slider gets the focus
SILENT_FINISH_DELAY = 700  # ms of quiet after the last window change before the result is spoken

WAIT_MESSAGE = _("Please wait for speed plugin to activate")
WAIT_DEACTIVATE_MESSAGE = _("Please wait for speed plugin to deactivate")
READY_MESSAGE = _(
	"Tempo control is ready. Use Left and Right Arrow for small changes in speed, Page Up and Page Down for larger "
	"changes, Home for the slowest speed and End for the fastest. Press Question mark for speed presets. "
	"Press Alt F4 after choosing your desired speed, to return to Winamp's main window."
)
PRESETS_HELP = _(
	"Press one for half speed, two for three quarter speed, three for less than normal speed, four for normal "
	"speed, five for one and a quarter speed, six for one and a half speed, seven for one and three quarter speed, "
	"and eight for double speed. After that use Bookamp's slider control again for finer or further control."
)
DISABLED_MESSAGE = _("Tempo control disabled")
FAILED_MESSAGE = _("Could not set up the tempo control. Nothing was left open. The details are in the NVDA log.")
PRESET_FAILED_MESSAGE = _("Could not set the tempo. The details are in the NVDA log.")


# What is said when a preset has been set, by its speed in percent.
PRESET_NAMES = {
	50: _("half speed"),
	75: _("three quarter speed"),
	85: _("less than normal speed"),
	100: _("normal speed"),
	125: _("one and a quarter speed"),
	150: _("one and a half speed"),
	175: _("one and three quarter speed"),
	200: _("double speed"),
}


def describePreset(percent):
	"""A speed in the way Bookamp writes it, for example 125 as "1,25x"."""
	return "%d,%02dx" % (percent // 100, percent % 100)


def parseSpeed(label):
	"""The speed in a label such as "1,25x", as a number of times normal speed. None if there is no number."""
	match = re.search(r"(\d+(?:[.,]\d+)?)", label or "")
	return float(match.group(1).replace(",", ".")) if match else None


def algorithmScore(label):
	"""How much an entry in Bookamp's list of algorithms is the one wanted: SoundTouch, best of all the WSOLA speech one."""
	lowered = label.lower()
	if "soundtouch" not in lowered:
		return 0
	if "wsola" in lowered and "speech" in lowered:
		return 3
	if "wsola" in lowered:
		return 2
	return 1


def pickEnableBox(boxes):
	"""The check box that turns Bookamp on, from a list of (window, text) pairs."""
	for word in ("enable", "włącz", "bookamp", "active"):
		for box, label in boxes:
			if word in label.lower():
				return box
	return boxes[0][0] if boxes else None


def findTempoControls(window):
	"""The Tempo slider in Bookamp's window and the text next to it that shows its value, or None.
	In Bookamp's window each slider has its name just before it and its value just after it."""
	controls = [c for c in W.descendants(window) if W.is_visible(c)]
	for index, control in enumerate(controls):
		if W.class_name(control) == "Static" and W.text(control).strip().lower().startswith("tempo"):
			bar = label = None
			for later in controls[index + 1:]:
				kind = W.class_name(later)
				if bar is None and kind == "msctls_trackbar32":
					bar = later
				elif bar is not None and kind == "Static":
					label = later
					break
			if bar and label:
				return bar, label
	return None


class Steps(object):
	"""Runs steps one after another without holding NVDA up. A step is a pair of a name and a function, and may have a
	third part, the time in ms it may take, with None for no limit. The function returns True when the step is done, or
	False to be asked again a moment later. A step that raises an error, or isn't done in time, stops everything."""

	def __init__(self, steps, onDone, onFail):
		self._steps = list(steps)
		self._onDone = onDone
		self._onFail = onFail
		self._index = 0
		self._waited = 0
		self._timer = None

	def start(self):
		self._tick()

	def cancel(self):
		if self._timer is not None:
			try:
				self._timer.Stop()
			except Exception:
				pass
			self._timer = None

	def _tick(self):
		self._timer = None
		name, step = self._steps[self._index][:2]
		limit = self._steps[self._index][2] if len(self._steps[self._index]) > 2 else STEP_TIMEOUT
		try:
			done = step()
		except Exception as error:
			self._onFail(name, error)
			return
		if done:
			self._index += 1
			self._waited = 0
			if self._index >= len(self._steps):
				self._onDone()
				return
			self._timer = core.callLater(10, self._tick)
		else:
			self._waited += TICK
			if limit is not None and self._waited >= limit:
				self._onFail(name, None)
				return
			self._timer = core.callLater(TICK, self._tick)


class TempoSetter(object):
	"""Moves the Tempo slider to a speed, one step at a time. The slider is moved to where that speed should be, then
	nudged until the text next to it shows the speed wanted."""

	def __init__(self, window, target, also=()):
		self.window = window
		self.target = target
		self.accept = (target,) + tuple(also)  # the speeds that count as having reached it
		self.label = None
		self._state = None

	def step(self):
		if self._state is None:
			found = findTempoControls(self.window)
			if found is None:
				return False
			bar, self.label = found
			current = parseSpeed(W.text(self.label))
			if current is None:
				return False
			if int(round(current * 100)) in self.accept:
				return True
			low, high = W.trackbar_range(bar)
			fraction = math.log(self.target / 100.0 / NEUTRAL_TEMPO) / math.log(TEMPO_RANGE)
			position = int(round(low + fraction * (high - low)))
			self._state = {"bar": bar, "low": low, "high": high, "position": position, "tries": 0, "best": None}
			W.trackbar_set(bar, self.window, position)
			return False
		state = self._state
		value = parseSpeed(W.text(self.label))
		if value is None:
			return False
		percent = int(round(value * 100))
		error = 0 if percent in self.accept else self.target - percent
		if state["best"] is None or abs(error) < abs(state["best"][0]):
			state["best"] = (error, state["position"])
		state["tries"] += 1
		if error != 0 and state["tries"] <= MAX_TRIES:
			slope = percent * math.log(TEMPO_RANGE) / max(1, state["high"] - state["low"])  # percent per slider position
			nudge = int(round(error / slope)) or (1 if error > 0 else -1)
			position = max(state["low"], min(state["high"], state["position"] + nudge))
			if position != state["position"]:
				state["position"] = position
				W.trackbar_set(state["bar"], self.window, position)
				return False
		if abs(error) > abs(state["best"][0]) and not state.get("backToBest"):
			# The last nudge went further from the speed wanted than an earlier one, so go back to that one.
			state["backToBest"] = True
			state["position"] = state["best"][1]
			W.trackbar_set(state["bar"], self.window, state["position"])
			return False
		return True


def _speechModeValue(name):
	"""One of NVDA's speech modes ("off" or "talk"), whatever this version of NVDA calls it. None if not known."""
	modes = getattr(speech, "SpeechMode", None)
	if modes is not None:
		for attribute in (name, name.upper(), name.lower()):
			if hasattr(modes, attribute):
				return getattr(modes, attribute)
	return getattr(speech, "speechMode_" + name, None)


def _getSpeechMode():
	try:
		return speech.getState().speechMode
	except AttributeError:
		return speech.speechMode


def _setSpeechMode(mode):
	try:
		speech.setSpeechMode(mode)
	except AttributeError:
		speech.speechMode = mode


class SpeechMute(object):
	"""Switches NVDA's speech off for a while, and back on. What is already being spoken carries on, but nothing new is
	said, whatever it is, so NVDA stays quiet while windows open and close. It is only touched if the speech is on to
	begin with, and it is always put back: by restore(), at the end of the run, or after MUTE_LIMIT."""

	def __init__(self):
		self._saved = None
		self._guard = None

	@property
	def active(self):
		return self._saved is not None

	def mute(self):
		if self._saved is not None:
			return True
		try:
			talk, off = _speechModeValue("talk"), _speechModeValue("off")
			current = _getSpeechMode()
			if talk is None or off is None or current != talk:
				return False
			_setSpeechMode(off)
		except Exception:
			log.debugWarning("Winamp Access: could not switch the speech off", exc_info=True)
			return False
		self._saved = current
		self._guard = core.callLater(MUTE_LIMIT, self.restore)
		return True

	def restore(self):
		if self._guard is not None:
			try:
				self._guard.Stop()
			except Exception:
				pass
			self._guard = None
		saved, self._saved = self._saved, None
		if saved is None:
			return
		try:
			# If something else has changed the speech mode meanwhile, that is respected.
			if _getSpeechMode() == _speechModeValue("off"):
				_setSpeechMode(saved)
		except Exception:
			log.error("Winamp Access: could not switch the speech back on", exc_info=True)


_NONE_ENTRY = re.compile(r"\b(none|no active|no dsp|no plug)", re.IGNORECASE)


class SpeedControl(object):

	def __init__(self, owner):
		self.owner = owner
		self._runner = None
		self._presetRunner = None
		self._ctx = {}
		self._mute = SpeechMute()
		self._finishTimer = None
		# Until this time (time.monotonic()) the speech of Bookamp's own controls is held back.
		self._quietUntil = 0.0
		self._announceTimer = None

	def terminate(self):
		for runner in (self._runner, self._presetRunner):
			if runner is not None:
				runner.cancel()
		self._runner = self._presetRunner = None
		self._cancelTimer("_finishTimer")
		self._cancelTimer("_announceTimer")
		self._mute.restore()

	def _cancelTimer(self, attribute):
		timer = getattr(self, attribute)
		setattr(self, attribute, None)
		if timer is not None:
			try:
				timer.Stop()
			except Exception:
				pass

	# -- is the plugin there? ---------------------------------------------------------------------------------------------

	def installed(self):
		places = []
		appPath = getattr(self.owner, "appPath", None)
		if appPath:
			places.append(os.path.join(os.path.dirname(appPath), "Plugins", PLUGIN_FILE))
		appData = os.environ.get("APPDATA")
		if appData:
			places.append(os.path.join(appData, "Winamp", "Plugins", PLUGIN_FILE))
		return any(os.path.isfile(place) for place in places)

	def _offerInstall(self):
		dialog = wx.MessageDialog(
			gui.mainFrame,
			_(
				"The tempo control needs the free Bookamp plugin, which is not installed.\n\n"
				"Choose Open download page to go to Bookamp's download page in your web browser. "
				"Nothing is downloaded or installed for you. After installing Bookamp yourself, restart Winamp if it needs it.\n\n"
				"Choose Cancel to leave things as they are."
			),
			_("Tempo control"),
			wx.YES_NO | wx.ICON_QUESTION | wx.YES_DEFAULT,
		)
		try:
			dialog.SetYesNoLabels(_("Open download page"), _("Cancel"))
		except Exception:
			log.debugWarning("Winamp Access: could not label the Bookamp buttons", exc_info=True)
		gui.runScriptModalDialog(dialog, self._installAnswered)

	def _installAnswered(self, result):
		if result == wx.ID_YES:
			os.startfile(DOWNLOAD_URL)

	# -- keeping NVDA quiet while windows open and close ----------------------------------------------------------------------

	def _quiet(self, step):
		"""A step that, if the speech could not be switched off, at least stops what NVDA is saying once it is done."""
		def run():
			done = step()
			if done and not self._mute.active:
				speech.cancelSpeech()
			return done
		return run

	# -- the two things that can be done ---------------------------------------------------------------------------------------

	def activate(self):
		"""Shift+Up Arrow: sets Bookamp up and gives the user its Tempo slider."""
		if self._runner is not None:
			self._busy()
			return
		if not self.installed():
			self._offerInstall()
			return
		quiet = self._quiet
		self._begin(
			([("let the message be spoken", self._pauseFor(HEAD_START))] if HEAD_START else []) + [
				("open Preferences", quiet(self._openPreferences)),
				("choose the DSP page", quiet(self._choosePage)),
				("find the plug-in list", self._findList),
				("choose Bookamp", quiet(self._chooseBookamp)),
				("wait for Winamp", self._pauseFor(PAUSE)),
				("open Bookamp's settings", self._openBookampSettings),
				("find Bookamp's window", quiet(self._findBookampWindow)),
				("set Bookamp up", quiet(self._configureBookamp)),
				("wait for Bookamp", self._pauseFor(PAUSE)),
				("give the Tempo slider the focus", self._focusTempoSlider),
				("wait until Bookamp is closed", self._waitForBookampToClose, None),
			] + self._closeSteps(),
			lambda: self._finish(), WAIT_MESSAGE,
		)

	def deactivate(self):
		"""Shift+Down Arrow: chooses no DSP plugin, which takes Bookamp out of the sound."""
		if self._runner is not None:
			self._busy()
			return
		if not self.installed():
			self._offerInstall()
			return
		quiet = self._quiet
		self._begin(
			([("let the message be spoken", self._pauseFor(HEAD_START))] if HEAD_START else []) + [
				("open Preferences", quiet(self._openPreferences)),
				("choose the DSP page", quiet(self._choosePage)),
				("find the plug-in list", self._findList),
				("choose no DSP", quiet(self._chooseNone)),
				("wait for Winamp", self._pauseFor(PAUSE)),
				("return to the Output page", quiet(self._chooseOutputPage)),
				("close Preferences", quiet(self._closePreferences)),
			],
			lambda: self._finish(DISABLED_MESSAGE, quiet=True), WAIT_DEACTIVATE_MESSAGE,
		)

	def _busy(self):
		"""Shift+Up or Shift+Down while a run is going on. While speech is switched off nothing can be said."""
		if not self._mute.active:
			ui.message(_("Please wait"))

	def presetQuiet(self):
		"""Whether the speech of Bookamp's own controls is being held back, because a preset is being set. While the
		slider is moved in small steps NVDA would say each position it passes through."""
		return time.monotonic() < self._quietUntil

	def _holdBack(self, seconds):
		self._quietUntil = max(self._quietUntil, time.monotonic() + seconds)

	def applyPreset(self, window, percent):
		"""Moves the Tempo slider in Bookamp's window to a set speed. Nothing is said while it moves. Once it has settled
		the name of the speed is said, unless the settings have the tempo control help turned off."""
		if self._presetRunner is not None:
			self._presetRunner.cancel()
		self._cancelTimer("_announceTimer")
		setter = TempoSetter(window, percent, PRESET_ALSO.get(percent, ()))
		self._holdBack(PRESET_STEP_QUIET)

		def step():
			self._holdBack(PRESET_STEP_QUIET)
			return setter.step()

		def done():
			self._presetRunner = None
			self._holdBack(PRESET_SETTLE + 0.1)
			self._announceTimer = core.callLater(int(PRESET_SETTLE * 1000), lambda: self._announcePreset(setter, percent))

		def failed(stepName, error):
			self._presetRunner = None
			self._holdBack(PRESET_SETTLE)
			log.error(
				"Winamp Access: could not set the tempo to %d percent (%s).\nWindows at the time:\n%s"
				% (percent, error or "it took too long", self._describeWindows(self.owner.processID)),
				exc_info=bool(error),
			)
			# A failure is worth hearing even when the help is turned off.
			ui.message(PRESET_FAILED_MESSAGE)

		self._presetRunner = Steps([("set the tempo", step)], done, failed)
		self._presetRunner.start()

	def _announcePreset(self, setter, percent):
		self._announceTimer = None
		if not settings.get("speakTempoHelp"):
			return
		label = W.text(setter.label) if setter.label else ""
		reached = parseSpeed(label)
		if reached is not None and int(round(reached * 100)) not in (percent,) + PRESET_ALSO.get(percent, ()):
			# The slider could not be made to show exactly this speed, so the speed it does show is said.
			ui.message(_("Tempo {speed}").format(speed=label))
		else:
			ui.message(PRESET_NAMES.get(percent) or _("Tempo {speed}").format(speed=label))

	# -- running it ------------------------------------------------------------------------------------------------------------

	def _closeSteps(self):
		return [
			("return to the Output page", self._chooseOutputPage),
			("close Preferences", self._closePreferences),
		]

	def _begin(self, steps, onDone, waitMessage=None):
		self._ctx = {}
		self._runner = Steps(steps, onDone, self._failed)
		if waitMessage:
			# Spoken first and then the speech is switched off, which doesn't cut the message short. The windows start to
			# open at once, so the work goes on while the message is being spoken.
			ui.message(waitMessage)
			self._mute.mute()
		self._runner.start()

	def _finish(self, message=None, quiet=False):
		"""Ends a run: goes back to the Winamp window that was in use and, if there is one, says the message.
		If speech was switched off, it stays off for a moment of quiet after going back, as Winamp's windows are still
		making NVDA react, and is switched on again just before the message is spoken."""
		self._runner = None
		self._restoreFocus()
		muted = self._mute.active
		if not muted and quiet:
			speech.cancelSpeech()

		def speak():
			self._finishTimer = None
			self._mute.restore()
			if message:
				ui.message(message)

		self._cancelTimer("_finishTimer")
		if muted or message:
			self._finishTimer = core.callLater(SILENT_FINISH_DELAY if (muted or quiet) else ANNOUNCE_DELAY, speak)

	def _failed(self, stepName, error):
		pid = self.owner.processID
		details = {k: v for k, v in self._ctx.items() if isinstance(v, (bool, int, float, str))}
		log.error(
			"Winamp Access: could not %s (%s).\nWhat was done: %r\nWindows at the time:\n%s"
			% (stepName, error or "it took too long", details, self._describeWindows(pid)),
			exc_info=bool(error),
		)
		for key in ("bookamp", "prefs"):
			window = self._ctx.get(key)
			if window and W.exists(window):
				W.close(window)
		self._finish(FAILED_MESSAGE)

	@staticmethod
	def _describeWindows(pid):
		try:
			return W.dump(pid)
		except Exception:
			return "(could not be listed)"

	def _restoreFocus(self):
		window = getattr(self.owner, "lastWinampWindow", None) or self.owner.mainWindow
		try:
			W.foreground(window)
		except Exception:
			log.debugWarning("Winamp Access: could not return to Winamp", exc_info=True)

	def _pauseFor(self, seconds):
		"""A step that does nothing for a while."""
		def pause():
			ctx = self._ctx
			started = ctx.setdefault("pauseStarted", time.monotonic())
			if time.monotonic() - started < seconds:
				return False
			del ctx["pauseStarted"]
			return True
		return pause

	# -- Winamp's Preferences ---------------------------------------------------------------------------------------------------

	def _preferencesWindow(self):
		for window in W.top_windows(self.owner.processID):
			if W.class_name(window) == "#32770" and W.find_child(window, "SysTreeView32"):
				return window
		return None

	def _openPreferences(self):
		ctx = self._ctx
		window = self._preferencesWindow()
		if window:
			ctx["prefs"] = window
			return True
		if not ctx.get("asked"):
			ctx["asked"] = True
			W.post(self.owner.mainWindow, WM_COMMAND, WINAMP_PREFERENCES, 0)
		return False

	def _choosePage(self):
		tree = W.find_child(self._ctx["prefs"], "SysTreeView32")
		if not tree:
			return False
		return W.tree_select(tree, self.owner.processID, lambda label: "dsp" in label.lower()) is not None

	def _chooseOutputPage(self):
		"""Puts Preferences back on its Output page before it is closed, so that it doesn't open on the DSP page next time."""
		ctx = self._ctx
		prefs = ctx.get("prefs")
		if not prefs or not W.exists(prefs):
			return True
		ctx["outputTries"] = ctx.get("outputTries", 0) + 1
		tree = W.find_child(prefs, "SysTreeView32")
		if tree and W.tree_select(tree, self.owner.processID, lambda label: label.strip().lower() == "output") is not None:
			return True
		return ctx["outputTries"] > 3  # if it can't be found, Preferences is closed anyway

	def _findList(self):
		ctx = self._ctx
		pid = self.owner.processID
		for control in W.descendants(ctx["prefs"]):
			if W.list_kind(control) and W.is_visible(control):
				texts = W.list_texts(control, pid)
				if any("bookamp" in t.lower() or _NONE_ENTRY.search(t) for t in texts):
					ctx["list"], ctx["texts"] = control, texts
					return True
		return False

	def _chooseBookamp(self):
		ctx = self._ctx
		for index, label in enumerate(ctx["texts"]):
			if "bookamp" in label.lower():
				W.list_select(ctx["list"], ctx["prefs"], self.owner.processID, index)
				return True
		raise RuntimeError("Bookamp is not in Winamp's list of DSP plug-ins: %r" % ctx["texts"])

	def _chooseNone(self):
		ctx = self._ctx
		for index, label in enumerate(ctx["texts"]):
			if _NONE_ENTRY.search(label):
				W.list_select(ctx["list"], ctx["prefs"], self.owner.processID, index)
				return True
		raise RuntimeError("Winamp's list of DSP plug-ins has no entry for no plug-in: %r" % ctx["texts"])

	def _closeWindow(self, key, fallbackWords):
		"""Closes a window and waits until it is gone. If it won't close, a button that closes it is pressed."""
		ctx = self._ctx
		window = ctx.get(key)
		if not window or not W.exists(window):
			return True
		if key + "Closing" not in ctx:
			ctx[key + "Closing"] = time.monotonic()
			W.close(window)
		elif time.monotonic() - ctx[key + "Closing"] > 1.5 and not ctx.get(key + "Pressed"):
			ctx[key + "Pressed"] = True
			for control in W.descendants(window):
				if W.class_name(control) == "Button" and any(word in W.text(control).lower() for word in fallbackWords):
					W.click(control)
					break
		return False

	def _closePreferences(self):
		return self._closeWindow("prefs", ("close", "zamknij"))

	# -- Bookamp's window ---------------------------------------------------------------------------------------------------------

	def _openBookampSettings(self):
		ctx = self._ctx
		for control in W.descendants(ctx["prefs"]):
			if W.is_visible(control) and W.class_name(control) == "Button" and W.button_kind(control) == "push":
				if "config" in W.text(control).lower():
					ctx["before"] = set(W.top_windows(self.owner.processID))
					W.click(control)
					return True
		return False

	def _findBookampWindow(self):
		ctx = self._ctx
		candidates = [w for w in W.top_windows(self.owner.processID) if w != ctx["prefs"]]
		for window in candidates:
			if "bookamp" in W.text(window).lower():
				ctx["bookamp"] = window
				return True
		for window in candidates:
			if window not in ctx["before"]:
				ctx["bookamp"] = window
				return True
		return False

	def _visibleControls(self):
		return [c for c in W.descendants(self._ctx["bookamp"]) if W.is_visible(c)]

	def _configureBookamp(self):
		"""Checks Bookamp's "Enable" box if it isn't checked, and chooses the SoundTouch algorithm if it isn't chosen."""
		ctx = self._ctx
		controls = self._visibleControls()
		if not ctx.get("enabledOk"):
			boxes = [(c, W.text(c)) for c in controls if W.class_name(c) == "Button" and W.button_kind(c) == "checkbox"]
			box = pickEnableBox(boxes)
			if box is None:
				return False
			if W.button_checked(box):
				ctx["enabledOk"] = True
			else:
				if not ctx.get("clickedEnable"):
					ctx["clickedEnable"] = True
					W.click(box)
				return False
		if not ctx.get("algorithmOk"):
			ctx["algorithmOk"] = self._chooseAlgorithm(ctx["bookamp"], controls)
		return bool(ctx["algorithmOk"])

	def _chooseAlgorithm(self, window, controls):
		"""Returns True once the SoundTouch algorithm is chosen, whether the choices are in a combo box or are radio
		buttons. The text of a combo box is the entry chosen in it, which is what is checked."""
		ctx = self._ctx
		combos = [c for c in controls if W.class_name(c) == "ComboBox"]
		for combo in combos:
			label = W.text(combo)
			if algorithmScore(label) >= 3 or label == ctx.get("chosen"):
				return True
		if combos:
			if not ctx.get("triedAlgorithm"):
				ctx["triedAlgorithm"] = True
				for combo in combos:
					chosen = W.combo_choose(combo, window, algorithmScore)
					if chosen is not None:
						ctx["chosen"] = chosen
						break
			return False
		radios = [(c, W.text(c)) for c in controls if W.class_name(c) == "Button" and W.button_kind(c) == "radio"]
		scores = [algorithmScore(label) for box, label in radios]
		if scores and max(scores) > 0:
			box = radios[scores.index(max(scores))][0]
			if W.button_checked(box):
				return True
			if not ctx.get("clickedAlgorithm"):
				ctx["clickedAlgorithm"] = True
				W.click(box)
		return False

	def _focusTempoSlider(self):
		"""Brings Bookamp's window to the front and puts the keyboard focus on its Tempo slider. Speech is not stopped
		here, so that NVDA says where the focus has landed. Then, unless the settings say not to, how to use it is said."""
		ctx = self._ctx
		found = findTempoControls(ctx["bookamp"])
		if found is None:
			return False
		self._mute.restore()
		W.foreground(ctx["bookamp"])
		W.focus_control(ctx["bookamp"], found[0])
		if settings.get("speakTempoHelp"):
			core.callLater(ANNOUNCE_DELAY, lambda: ui.message(READY_MESSAGE))
		return True

	def _waitForBookampToClose(self):
		"""Waits for the user to close Bookamp's window, which is the signal that they have chosen their speed."""
		return not W.exists(self._ctx["bookamp"])

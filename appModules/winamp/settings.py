# Winamp Access: the settings that are kept between sessions, and the dialog that changes them.
# Copyright (C) 2026 Yamuna Jivana Dasa <ykhandoo@gmail.com>
# This file is covered by the GNU General Public License, version 2 (GPL-2.0).
# See the LICENSE file at https://github.com/ykhandoo108/WinampAccess for the full text.

import addonHandler
import config
import core
import winUser
import wx
from gui import guiHelper
from logHandler import log

addonHandler.initTranslation()

SECTION = "WinampAccess"
DEFAULT_JUMP_SECONDS = 5
DEFAULT_REVIEW_SECONDS = 6

config.conf.spec[SECTION] = {
	"speakVolumePanning": "boolean(default=True)",
	"speakEqualizer": "boolean(default=True)",
	"confirmAggressive": "boolean(default=True)",
	"speakTempoHelp": "boolean(default=True)",
	"playAfterGoTo": "boolean(default=True)",
	# True: going to a bookmark replaces the playlist with the bookmark's file. False: the playlist is kept.
	"replacePlaylistOnGoTo": "boolean(default=False)",
	"jumpSeconds": "integer(default=%d, min=1, max=86400)" % DEFAULT_JUMP_SECONDS,
	"reviewSeconds": "integer(default=%d, min=1, max=86400)" % DEFAULT_REVIEW_SECONDS,
}

# The on/off choices in the dialog: the setting, the group's label, and what each of the two radio buttons says.
CHOICES = (
	(
		"speakVolumePanning",
		_("Volume and panning"),
		_("Volume and panning reports and presets are spoken"),
		_("Volume and panning reports and presets are silent"),
	),
	(
		"speakEqualizer",
		_("Preamp and equalizer"),
		_("Preamp and equalizer controls and presets are spoken"),
		_("Preamp and equalizer controls and presets are silent"),
	),
	(
		"confirmAggressive",
		_("Aggressive changes to sound"),
		_("Aggressive changes to sound, such as maximum volume, mute, and minimum, maximum and flatten equalizer jumps, require confirmation"),
		_("Aggressive changes to sound, such as maximum volume, mute, and minimum, maximum and flatten equalizer jumps, do not require confirmation"),
	),
	(
		"speakTempoHelp",
		_("Tempo control help and preset names"),
		_("Speak tempo control help and preset names"),
		_("Do not speak tempo control help or preset names"),
	),
	(
		"playAfterGoTo",
		_("Bookmarks"),
		_("Play media after the Go to bookmark button is pressed"),
		_("Pause media after the Go to bookmark button is pressed"),
	),
	(
		"replacePlaylistOnGoTo",
		_("Bookmarks and the playlist"),
		_("Do not keep previous playlist when going to a bookmark"),
		_("Keep previous playlist when going to a bookmark"),
	),
)


def get(name):
	return config.conf[SECTION][name]


def put(name, value):
	config.conf[SECTION][name] = value
	save()


def save():
	try:
		config.conf.save()
	except Exception:
		log.debugWarning("Winamp Access: could not save the settings", exc_info=True)


def applyChoices(values):
	"""Stores the answers from the dialog. values maps each setting's name to True (the first radio button) or False."""
	for name, value in values.items():
		config.conf[SECTION][name] = bool(value)
	save()


class SettingsDialog(wx.Dialog):

	def __init__(self, parent):
		super().__init__(parent, title=_("Winamp Access settings"))
		main = wx.BoxSizer(wx.VERTICAL)
		self._boxes = []
		for name, label, onText, offText in CHOICES:
			box = wx.RadioBox(self, label=label, choices=[onText, offText], majorDimension=1, style=wx.RA_SPECIFY_COLS)
			box.SetSelection(0 if get(name) else 1)
			main.Add(box, flag=wx.ALL | wx.EXPAND, border=guiHelper.BORDER_FOR_DIALOGS)
			self._boxes.append((name, box))
		main.Add(
			self.CreateButtonSizer(wx.OK | wx.CANCEL),
			flag=wx.ALL | wx.ALIGN_RIGHT,
			border=guiHelper.BORDER_FOR_DIALOGS,
		)
		self.SetSizerAndFit(main)
		self.CentreOnScreen()
		self.Bind(wx.EVT_BUTTON, self.onOk, id=wx.ID_OK)
		self.Bind(wx.EVT_SHOW, self.onShow)
		self._boxes[0][1].SetFocus()

	def onShow(self, event):
		# Opened from Winamp, the dialog can start behind it. Bring it forward when it appears, and check again after a
		# moment, because a slow first opening can still be settling.
		if event.IsShown():
			wx.CallAfter(self._takeForeground)
			core.callLater(250, self._takeForeground, True)
			core.callLater(700, self._takeForeground, True)
		event.Skip()

	def _takeForeground(self, onlyIfNeeded=False):
		"""Brings the dialog in front of Winamp and puts the focus in it."""
		try:
			if onlyIfNeeded and self.IsActive():
				return
			import ctypes

			handle = self.GetHandle()
			user32 = ctypes.windll.user32
			foreground = user32.GetForegroundWindow()
			foregroundThread = user32.GetWindowThreadProcessId(foreground, None)
			thisThread = ctypes.windll.kernel32.GetCurrentThreadId()
			attached = foregroundThread and foregroundThread != thisThread
			if attached:
				user32.AttachThreadInput(thisThread, foregroundThread, True)
			try:
				self.Raise()
				winUser.setForegroundWindow(handle)
				user32.BringWindowToTop(handle)
			finally:
				if attached:
					user32.AttachThreadInput(thisThread, foregroundThread, False)
			self._boxes[0][1].SetFocus()
		except RuntimeError:
			pass  # the dialog has already closed
		except Exception:
			log.debugWarning("Winamp Access: could not bring the settings to the front", exc_info=True)

	def onOk(self, event):
		applyChoices({name: box.GetSelection() == 0 for name, box in self._boxes})
		self.EndModal(wx.ID_OK)

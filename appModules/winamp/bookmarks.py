# Winamp Access: the Bookmarks manager.
# Copyright (C) 2026 Yamuna Jivana Dasa <ykhandoo@gmail.com>
# This file is covered by the GNU General Public License, version 2 (GPL-2.0).
# See the LICENSE file at https://github.com/ykhandoo108/WinampAccess for the full text.
#
# A bookmark is a name and a position in time, and the file it was made in, which can be loaded again when going to it.
# The bookmarks live in a plain text file called WinampAccess.wab (Winamp Access Bookmark) in NVDA's user configuration
# folder. Each bookmark takes three lines:
#
#     name ` minutes:seconds
#     File: "drive:\path\filename.ext"
#     Include file when going to bookmark: Yes, Include file when moving bookmark to new position: Yes
#
# The first line is the name, a space, the grave accent, a space, and the position, for example "Chapter 3 ` 1050:25".
# The second is the full path of the file in quotation marks, empty ("") if it is not known. The third is the state of
# the two checkboxes, Yes for checked and No for unchecked. A bookmark of only the first line, from before the other two
# were added, is still read, with the file left out and both options checked.
# Control+Shift+B opens the manager from any Winamp window.

import ctypes
import os
from collections import namedtuple
import re
import string
import time
import unicodedata

import addonHandler
import core
import globalVars
import gui
import speech
import ui
import winUser
import wx
from logHandler import log
from speech.commands import BreakCommand

from . import settings

addonHandler.initTranslation()

FILE_NAME = "WinampAccess.wab"
WILDCARD = "Winamp Access Bookmark files (*.wab)|*.wab"

SEPARATOR = " ` "
TIME_WIDTH = len("9999:59")  # the widest position that can be written, which is also the widest that can be recorded
MAX_SECONDS = 9999 * 60 + 59
# A bookmark never goes over one line. The name may use whatever is left of the line after the separator and the time.
LINE_LIMIT = 255
NAME_LIMIT = LINE_LIMIT - len(SEPARATOR) - TIME_WIDTH

COUNT_GAP_MS = 50  # between the state of the item and the number selected
GAP_MS = 150  # between the name of a bookmark and its position, as the list is moved through
NAVIGATION_DELAY = 100  # ms to let NVDA speak the name of the item first
FOCUS_DELAY = 350

KEYS_THAT_MOVE = (
	wx.WXK_UP, wx.WXK_DOWN, wx.WXK_HOME, wx.WXK_END, wx.WXK_PAGEUP, wx.WXK_PAGEDOWN,
)
LB_GETCARETINDEX = 0x019F
LB_SETCARETINDEX = 0x019E

_LINE = re.compile(r"^([^`]+) ` ([0-9]{1,4}):([0-5][0-9])$")
_FILE = re.compile(r'^File: "([^"]*)"$')
_OPTIONS = re.compile(
	r"^Include file when going to bookmark: (Yes|No), "
	r"Include file when moving bookmark to new position: (Yes|No)$"
)
PATH_LIMIT = 1024

Bookmark = namedtuple("Bookmark", "name seconds path goWithFile moveWithFile")


class CorruptFile(Exception):
	"""A bookmark file that does not follow the format described above."""


# ----------------------------------------------------------------------------------------------------------------------
# Names, times and the file
# ----------------------------------------------------------------------------------------------------------------------

def isAllowedCharacter(character):
	"""Letters, digits, spaces and punctuation (brackets, dashes and the underscore included). Never the grave accent."""
	if character == "`":
		return False
	return (
		character.isalnum() or character == " " or character in string.punctuation
		or unicodedata.category(character).startswith("P")
	)


def isValidName(name):
	return (
		0 < len(name) <= NAME_LIMIT and name == name.strip() and all(isAllowedCharacter(c) for c in name)
	)


def formatTime(seconds):
	minutes, seconds = divmod(int(seconds), 60)
	return "%d:%02d" % (minutes, seconds)


def formatLines(bookmark):
	"""The three lines of a bookmark in the file."""
	path = bookmark.path if '"' not in bookmark.path and len(bookmark.path) <= PATH_LIMIT else ""
	return (
		bookmark.name + SEPARATOR + formatTime(bookmark.seconds),
		'File: "%s"' % path,
		"Include file when going to bookmark: %s, Include file when moving bookmark to new position: %s" % (
			"Yes" if bookmark.goWithFile else "No", "Yes" if bookmark.moveWithFile else "No"
		),
	)


def describeTime(seconds):
	"""A position as spoken text, in minutes and seconds."""
	minutes, seconds = divmod(int(seconds), 60)
	minutesText = _("%d minute") % minutes if minutes == 1 else _("%d minutes") % minutes
	secondsText = _("%d second") % seconds if seconds == 1 else _("%d seconds") % seconds
	return "%s, %s" % (minutesText, secondsText)


def parseLine(line):
	"""(name, seconds) for one line of a bookmark file. Raises CorruptFile if the line is not a bookmark."""
	match = _LINE.match(line)
	if not match or len(line) > LINE_LIMIT:
		raise CorruptFile(line)
	name = match.group(1)
	if not isValidName(name):
		raise CorruptFile(line)
	return name, int(match.group(2)) * 60 + int(match.group(3))


def readFile(path):
	"""The bookmarks in a file, as a list of Bookmark. Empty lines are ignored.
	Raises CorruptFile if anything in the file is not as described above, and OSError if it can't be read."""
	with open(path, "rb") as handle:
		raw = handle.read()
	try:
		text = raw.decode("utf-8-sig")
	except UnicodeDecodeError:
		raise CorruptFile("not text")
	lines = [line for line in text.splitlines() if line.strip()]
	bookmarks = []
	index = 0
	while index < len(lines):
		name, seconds = parseLine(lines[index])
		index += 1
		if index < len(lines) and lines[index].startswith("File:") and not _LINE.match(lines[index]):
			fileMatch = _FILE.match(lines[index])
			if not fileMatch or len(fileMatch.group(1)) > PATH_LIMIT or index + 1 >= len(lines):
				raise CorruptFile(lines[index])
			optionsMatch = _OPTIONS.match(lines[index + 1])
			if not optionsMatch:
				raise CorruptFile(lines[index + 1])
			bookmarks.append(
				Bookmark(name, seconds, fileMatch.group(1), optionsMatch.group(1) == "Yes", optionsMatch.group(2) == "Yes")
			)
			index += 2
		else:
			bookmarks.append(Bookmark(name, seconds, "", True, True))
	return bookmarks


def writeFile(path, entries):
	"""Writes the bookmarks, three lines each, replacing the file."""
	text = "".join(line + "\r\n" for bookmark in entries for line in formatLines(bookmark))
	temporary = path + ".tmp"
	with open(temporary, "wb") as handle:
		handle.write(text.encode("utf-8"))
	os.replace(temporary, path)


def wabPath():
	return os.path.join(globalVars.appArgs.configPath, FILE_NAME)


# ----------------------------------------------------------------------------------------------------------------------
# Small dialogs
# ----------------------------------------------------------------------------------------------------------------------

class _Described(wx.Accessible):
	"""Gives a control a description, which NVDA speaks after its name without cutting that off."""

	def __init__(self, window, description):
		super().__init__(window)
		self._description = description

	def GetDescription(self, childId):
		return wx.ACC_OK, self._description


def describe(window, description):
	try:
		accessible = _Described(window, description)
		window.SetAccessible(accessible)
		window._winampAccessible = accessible  # it must be kept alive
	except Exception:
		log.debugWarning("Winamp Access: could not set a description, using a tooltip", exc_info=True)
		window.SetToolTip(description)


def _readOnlyField(dialog, text):
	field = wx.TextCtrl(dialog, value=text, style=wx.TE_MULTILINE | wx.TE_READONLY, size=(520, 130))
	return field


class NoticeDialog(wx.Dialog):
	"""A message in a read-only edit field with an OK button."""

	def __init__(self, parent, text, title=None):
		super().__init__(parent, title=title or _("Winamp Access Bookmarks"))
		sizer = wx.BoxSizer(wx.VERTICAL)
		self.field = _readOnlyField(self, text)
		sizer.Add(self.field, flag=wx.ALL | wx.EXPAND, border=12)
		sizer.Add(self.CreateButtonSizer(wx.OK), flag=wx.ALL | wx.ALIGN_RIGHT, border=12)
		self.SetSizerAndFit(sizer)
		self.CentreOnScreen()
		self.Bind(wx.EVT_CHAR_HOOK, self.onKey)
		self.field.SetFocus()

	def onKey(self, event):
		if event.GetKeyCode() == wx.WXK_ESCAPE:
			self.EndModal(wx.ID_OK)
		else:
			event.Skip()


def notice(parent, text):
	dialog = NoticeDialog(parent, text)
	try:
		dialog.ShowModal()
	finally:
		dialog.Destroy()


class YesNoDialog(wx.Dialog):
	"""A question in a read-only edit field, with Yes and No buttons. Escape is No."""

	def __init__(self, parent, text):
		super().__init__(parent, title=_("Winamp Access Bookmarks"))
		sizer = wx.BoxSizer(wx.VERTICAL)
		self.field = _readOnlyField(self, text)
		sizer.Add(self.field, flag=wx.ALL | wx.EXPAND, border=12)
		buttons = wx.BoxSizer(wx.HORIZONTAL)
		yes = wx.Button(self, wx.ID_YES)
		no = wx.Button(self, wx.ID_NO)
		buttons.Add(yes, flag=wx.RIGHT, border=8)
		buttons.Add(no)
		sizer.Add(buttons, flag=wx.ALL | wx.ALIGN_RIGHT, border=12)
		self.SetSizerAndFit(sizer)
		self.CentreOnScreen()
		yes.Bind(wx.EVT_BUTTON, lambda event: self.EndModal(wx.ID_YES))
		no.Bind(wx.EVT_BUTTON, lambda event: self.EndModal(wx.ID_NO))
		self.Bind(wx.EVT_CHAR_HOOK, self.onKey)
		self.field.SetFocus()

	def onKey(self, event):
		if event.GetKeyCode() == wx.WXK_ESCAPE:
			self.EndModal(wx.ID_NO)
		else:
			event.Skip()


class CorruptDialog(YesNoDialog):
	"""Says that the bookmark file is not in the right format and asks whether to start a new one."""

	def __init__(self, parent):
		super().__init__(
			parent,
			_(
				"Bookmark file seems to be corrupt. Create a new bookmark file? Answering Yes will overwrite the "
				"existing bookmark file and all existing bookmarks in it will be overwritten. This process cannot "
				"be reversed"
			),
		)


class FileNotFoundDialog(YesNoDialog):
	"""The file of a bookmark is not there. Yes goes to the position in the track that is current."""

	def __init__(self, parent):
		super().__init__(parent, _("File not found. Move within existing file anyway?"))


class ImportChoiceDialog(wx.Dialog):
	"""Asks whether an imported file goes into the existing bookmarks or replaces them."""

	EXISTING = wx.NewIdRef()
	REPLACE = wx.NewIdRef()

	def __init__(self, parent):
		super().__init__(parent, title=_("Import Bookmark file"))
		sizer = wx.BoxSizer(wx.VERTICAL)
		for identifier, label in (
			(
				self.EXISTING,
				_(
					"Import into existing bookmark file? You could end up with duplicate bookmarks between the "
					"imported and existing file."
				),
			),
			(
				self.REPLACE,
				_("Import as new file? All existing bookmarks will be lost and replaced by the imported bookmark file."),
			),
		):
			button = wx.Button(self, identifier, label)
			button.SetMinSize((460, 60))
			try:
				handle = button.GetHandle()
				style = ctypes.windll.user32.GetWindowLongW(handle, -16)
				ctypes.windll.user32.SetWindowLongW(handle, -16, style | 0x2000)  # BS_MULTILINE: let the label wrap
			except Exception:
				pass
			button.Bind(wx.EVT_BUTTON, self.onChoice)
			sizer.Add(button, flag=wx.ALL | wx.EXPAND, border=8)
		self.SetSizerAndFit(sizer)
		self.CentreOnScreen()
		self.Bind(wx.EVT_CHAR_HOOK, self.onKey)

	def onChoice(self, event):
		self.EndModal(event.GetId())

	def onKey(self, event):
		if event.GetKeyCode() == wx.WXK_ESCAPE:
			self.EndModal(wx.ID_CANCEL)
		else:
			event.Skip()


class AddBookmarkDialog(wx.Dialog):
	"""The name of a bookmark and its two checkboxes, to add a bookmark or to edit one.
	Winamp's position and the file playing are read when OK is pressed."""

	def __init__(self, parent, appModule, editing=None):
		"""editing is None when adding. To edit, it is (the index of the bookmark in the file, the Bookmark)."""
		super().__init__(parent, title=_("Add bookmark") if editing is None else _("Edit bookmark"))
		self.appModule = appModule
		self.editing = editing
		self.name = None
		self.seconds = None
		self.path = None
		self.goWithFile = True
		self.moveWithFile = True
		sizer = wx.BoxSizer(wx.VERTICAL)
		label = wx.StaticText(
			self,
			label=(
				_(
					"Please enter bookmark name. When you press Ok, your current Winamp file position will be "
					"recorded for this bookmark."
				)
				if editing is None
				else _(
					"Please edit the bookmark name and its options. When you press Ok, your current Winamp file "
					"position will be recorded for this bookmark."
				)
			),
		)
		label.Wrap(480)
		sizer.Add(label, flag=wx.ALL | wx.EXPAND, border=12)
		self.field = wx.TextCtrl(self, size=(480, -1))
		self.field.SetMaxLength(NAME_LIMIT)
		sizer.Add(self.field, flag=wx.LEFT | wx.RIGHT | wx.EXPAND, border=12)
		self.goBox = wx.CheckBox(self, label=_("Include file when going to bookmark"))
		self.moveBox = wx.CheckBox(self, label=_("Include file when moving bookmark to new position"))
		sizer.Add(self.goBox, flag=wx.LEFT | wx.TOP | wx.RIGHT, border=12)
		sizer.Add(self.moveBox, flag=wx.LEFT | wx.TOP | wx.RIGHT, border=12)
		if editing is not None:
			bookmark = editing[1]
			self.field.SetValue(bookmark.name)
			self.field.SelectAll()
			self.goBox.SetValue(bookmark.goWithFile)
			self.moveBox.SetValue(bookmark.moveWithFile)
		else:
			self.goBox.SetValue(True)
			self.moveBox.SetValue(True)
		sizer.Add(self.CreateButtonSizer(wx.OK | wx.CANCEL), flag=wx.ALL | wx.ALIGN_RIGHT, border=12)
		self.SetSizerAndFit(sizer)
		self.CentreOnScreen()
		self.field.Bind(wx.EVT_CHAR, self.onChar)
		self.field.Bind(wx.EVT_TEXT, self.onText)
		self.Bind(wx.EVT_BUTTON, self.onOk, id=wx.ID_OK)
		self.field.SetFocus()

	def onChar(self, event):
		code = event.GetUnicodeKey()
		if code >= 32 and code != 127 and not isAllowedCharacter(chr(code)):
			ui.message(_("That character is not allowed in a bookmark name"))
			return
		event.Skip()

	def onText(self, event):
		# Text pasted in may hold characters that are not allowed. They are taken out.
		value = self.field.GetValue()
		cleaned = "".join(c for c in value if isAllowedCharacter(c))
		if cleaned != value:
			position = self.field.GetInsertionPoint()
			self.field.ChangeValue(cleaned)
			self.field.SetInsertionPoint(max(0, position - (len(value) - len(cleaned))))
			ui.message(_("That character is not allowed in a bookmark name"))

	def _refuse(self, text):
		notice(self, text)
		self.field.SetFocus()

	def onOk(self, event):
		name = self.field.GetValue().strip()
		if not name:
			self._refuse(_("Please type a name for the bookmark."))
			return
		if not isValidName(name):
			self._refuse(_("That bookmark name can't be used. Type another name"))
			return
		try:
			existing = readFile(wabPath()) if os.path.exists(wabPath()) else []
		except CorruptFile:
			existing = []  # the manager deals with a damaged file when it reads it again
		except OSError:
			existing = []
		if any(
			name == other.name and (self.editing is None or index != self.editing[0])
			for index, other in enumerate(existing)
		):
			self._refuse(_("That bookmark name already exists with its own bookmark position. Type another name"))
			return
		position = self.appModule.trackPosition()
		if position is None and self.editing is None:
			self._refuse(_("Nothing is playing in Winamp, so there is no position to record."))
			return
		# While editing, with nothing playing, the position and file the bookmark has are kept.
		self.seconds = None if position is None else min(int(position), MAX_SECONDS)
		self.path = None if position is None else self.appModule.currentFile()
		self.name = name
		self.goWithFile = self.goBox.GetValue()
		self.moveWithFile = self.moveBox.GetValue()
		self.EndModal(wx.ID_OK)


# ----------------------------------------------------------------------------------------------------------------------
# The Bookmarks manager
# ----------------------------------------------------------------------------------------------------------------------

class BookmarksDialog(wx.Dialog):

	def __init__(self, parent, appModule):
		super().__init__(parent, title=_("Winamp Access Bookmarks"))
		self.appModule = appModule
		self.path = wabPath()
		self.seekTo = None  # where to go in Winamp once the manager has closed
		self.loadPath = ""  # and the file to load first, if there is one
		self._entries = []
		self._announced = -1
		self._timer = None
		self._keyMode = None  # what the last key in the list was, so that the right thing is spoken
		self._previousSelection = set()

		sizer = wx.BoxSizer(wx.VERTICAL)
		label = wx.StaticText(self, label=_("Bookmarks"))
		sizer.Add(label, flag=wx.LEFT | wx.TOP | wx.RIGHT, border=12)
		self.list = wx.ListBox(self, style=wx.LB_EXTENDED, size=(480, 240))
		sizer.Add(self.list, proportion=1, flag=wx.ALL | wx.EXPAND, border=12)

		self.goToButton = self._button(sizer, _("Go to bookmark"), self.onGoTo)
		self.moveButton = self._button(sizer, _("Move bookmark to new position"), self.onMove)
		self.editButton = self._button(sizer, _("Edit bookmark"), self.onEdit)
		self.deleteButton = self._button(
			sizer, _("Delete selected Bookmarks"), self.onDelete,
			_(
				"To delete more than one bookmark, go to the multi-selection Listbox, use shift key with up and down "
				"arrows to select contiguous bookmarks. Hold Control down, navigate with up and down arrows, and press "
				"space bar to make non-contiguous selection of bookmarks first."
			),
		)
		self.addButton = self._button(sizer, _("Add bookmark"), self.onAdd)
		self.importButton = self._button(sizer, _("Import Bookmark file"), self.onImport)
		self.exportButton = self._button(sizer, _("Export bookmark file"), self.onExport)
		self.exportSelectedButton = self._button(
			sizer, _("Export selected bookmarks to file"), self.onExportSelected,
			_(
				"First select all the bookmarks in the Multi Selection Listbox before using this function. If only one "
				"bookmark is selected here, only one bookmark will be exported. Shift key selects contiguous items. "
				"Hold down the Control key for non-contiguous selections and use space bar to select individual "
				"bookmarks."
			),
		)
		self.closeButton = self._button(sizer, _("Close"), self.onClose, _("Returns to Winamp"), wx.ID_CLOSE)
		self.SetEscapeId(wx.ID_CLOSE)
		self.SetSizerAndFit(sizer)
		self.CentreOnScreen()

		self.list.Bind(wx.EVT_LISTBOX, self.onSelectionChanged)
		self.list.Bind(wx.EVT_LISTBOX_DCLICK, self.onGoTo)
		self.list.Bind(wx.EVT_KEY_DOWN, self.onListKeyDown)
		self.list.Bind(wx.EVT_SET_FOCUS, self.onListFocus)
		self.Bind(wx.EVT_CHAR_HOOK, self.onCharHook)
		self.Bind(wx.EVT_CLOSE, self.onWindowClose)
		self.Bind(wx.EVT_SHOW, self.onShow)
		self.Bind(wx.EVT_WINDOW_DESTROY, self.onDestroy)

		# The Winamp Access global plugin uses these to keep NVDA quiet where Winamp Access speaks for itself.
		globalVars.winampAccessBookmarkList = self.list.GetHandle()
		globalVars.winampAccessSilenceUntil = 0

		if self._load():
			self.list.SetFocus()

	def onShow(self, event):
		if event.IsShown():
			wx.CallAfter(self._takeForeground)
			core.callLater(250, self._takeForeground, True)
		event.Skip()

	def _takeForeground(self, onlyIfNeeded=False):
		"""Brings the manager in front of Winamp, so it never opens unnoticed in the background, and puts the focus in
		the list."""
		try:
			if onlyIfNeeded and self.IsActive():
				return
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
			self.list.SetFocus()
		except RuntimeError:
			pass  # the manager has already closed
		except Exception:
			log.debugWarning("Winamp Access: could not bring the Bookmarks manager to the front", exc_info=True)

	def onDestroy(self, event):
		if event.GetEventObject() is self:
			globalVars.winampAccessBookmarkList = None
			globalVars.winampAccessSilenceUntil = 0
		event.Skip()

	def _silenceNvda(self, silent):
		"""While Winamp Access speaks for a key itself, NVDA's own speech for the list is kept quiet."""
		globalVars.winampAccessSilenceUntil = time.monotonic() + 0.7 if silent else 0

	def _button(self, sizer, label, handler, description=None, identifier=wx.ID_ANY):
		button = wx.Button(self, identifier, label)
		button.Bind(wx.EVT_BUTTON, handler)
		if description:
			describe(button, description)
		sizer.Add(button, flag=wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, border=12)
		return button

	# -- the file and the list ------------------------------------------------------------------------------------------

	def _read(self):
		"""Reads the file, making it if there is none. Returns the bookmarks. Raises CorruptFile or OSError."""
		if not os.path.exists(self.path):
			writeFile(self.path, [])
			return []
		return readFile(self.path)

	def _load(self, select=()):
		"""Fills the list from the file. Returns False if the manager had to close."""
		try:
			entries = self._read()
		except CorruptFile:
			if not self._askToStartAgain():
				return False
			entries = []
		except OSError as error:
			log.debugWarning("Winamp Access: could not read the bookmark file", exc_info=True)
			notice(self, _("The bookmark file could not be read: {error}").format(error=error))
			self.EndModal(wx.ID_CLOSE)
			return False
		self._entries = entries
		self._announced = -1
		self.list.Set([bookmark.name for bookmark in entries])
		for index in select:
			if 0 <= index < len(entries):
				self.list.SetSelection(index)
		self._updateButtons()
		return True

	def _askToStartAgain(self):
		"""The file is damaged. Yes replaces it with an empty one, No closes the manager."""
		dialog = CorruptDialog(self)
		try:
			answer = dialog.ShowModal()
		finally:
			dialog.Destroy()
		if answer != wx.ID_YES:
			self.EndModal(wx.ID_CLOSE)
			return False
		try:
			if os.path.exists(self.path):
				os.remove(self.path)
			writeFile(self.path, [])
		except OSError as error:
			notice(self, _("A new bookmark file could not be created: {error}").format(error=error))
			self.EndModal(wx.ID_CLOSE)
			return False
		return True

	def _fresh(self):
		"""Reads the file again before a change and makes sure the list still shows it. Returns the bookmarks, or None
		if the file has changed since the list was filled, in which case the list is filled again."""
		try:
			entries = self._read()
		except CorruptFile:
			self._load()
			return None
		except OSError:
			self._load()
			return None
		if entries != self._entries:
			self._load()
			notice(self, _("The bookmark file has changed. The list has been updated. Please try again."))
			return None
		return entries

	def _save(self, entries):
		try:
			writeFile(self.path, entries)
		except OSError as error:
			log.debugWarning("Winamp Access: could not write the bookmark file", exc_info=True)
			notice(self, _("The bookmark file could not be saved: {error}").format(error=error))
			return False
		return True

	def _selected(self):
		return [index for index in self.list.GetSelections() if index < len(self._entries)]

	def _updateButtons(self):
		count = len(self._selected())
		self.goToButton.Enable(count == 1)
		self.moveButton.Enable(count == 1)
		self.editButton.Enable(count == 1)
		self.deleteButton.Enable(count >= 1)
		self.exportSelectedButton.Enable(count >= 1)
		focused = self.FindFocus()
		if focused is not None and not focused.IsEnabled():
			(self.list if self._entries else self.addButton).SetFocus()

	def _focusList(self, index=None):
		"""Puts the focus back in the list. When a dialog that a button opened closes, Windows can hand the focus back to
		that button a moment later, so this is checked again shortly after. With an index, the list is not to say the
		time of that bookmark, because what was just said already includes it."""
		def focus():
			try:
				target = self.list if self._entries else self.addButton
				if self.FindFocus() is not target:
					target.SetFocus()
					if index is not None:
						self._stopTimer()
						self._announced = index
			except RuntimeError:
				pass  # the manager has closed

		focus()
		wx.CallAfter(focus)
		core.callLater(200, focus)

	def _position(self):
		"""Winamp's position now in seconds, or None, after saying so if nothing is playing."""
		position = self.appModule.trackPosition()
		if position is None:
			notice(self, _("Nothing is playing in Winamp, so there is no position to record."))
			return None
		return min(int(position), MAX_SECONDS)

	# -- moving through the list ----------------------------------------------------------------------------------------

	def _stopTimer(self):
		if self._timer is not None:
			try:
				self._timer.Stop()
			except Exception:
				pass
			self._timer = None

	def _scheduleAnnouncement(self, delay=NAVIGATION_DELAY):
		self._stopTimer()
		self._timer = core.callLater(delay, self._announce)

	def _caret(self):
		return ctypes.windll.user32.SendMessageW(self.list.GetHandle(), LB_GETCARETINDEX, 0, 0)

	def _setCaret(self, index):
		ctypes.windll.user32.SendMessageW(self.list.GetHandle(), LB_SETCARETINDEX, index, 0)

	def _announce(self):
		"""Speaks what the last key in the list did. Moving on its own: NVDA has spoken the name, so after a gap comes
		the position. Moving with Shift or Control, and Space: whether the bookmark is selected, then how many are."""
		self._timer = None
		mode, self._keyMode = self._keyMode or "time", None
		try:
			index = self._caret()
			if index < 0 or index >= len(self._entries):
				return
			name = self._entries[index][0]
			if mode == "time":
				if index == self._announced:
					return
				self._announced = index
				speech.speak([BreakCommand(GAP_MS), describeTime(self._entries[index][1])])
				return
			now = set(self._selected())
			total = [BreakCommand(COUNT_GAP_MS), _("{count} selected").format(count=len(now))]
			if mode == "all":
				parts = list(total)
			elif mode == "space":
				parts = [_("Selected") if index in now else _("Unselected")] + total
			else:
				added = now - self._previousSelection
				removed = self._previousSelection - now
				if added or index in now and not removed:
					parts = [_("Selected"), name] + total
				elif removed and len(removed) == 1:
					parts = [_("Unselected"), self._entries[min(removed)][0]] + total
				elif removed:
					parts = [_("Unselected"), _("{count} bookmarks").format(count=len(removed))] + total
				else:
					parts = [_("Unselected"), name] + total
			speech.cancelSpeech()  # NVDA's own speaking of the item is replaced by this
			speech.speak(parts)
		except RuntimeError:
			pass  # the manager has already closed

	def onListFocus(self, event):
		self._announced = -1
		if self._entries:
			self._scheduleAnnouncement(FOCUS_DELAY)
		event.Skip()

	def onSelectionChanged(self, event):
		self._updateButtons()
		if self._keyMode is None:  # the mouse, for instance. Keys have already said what they will speak.
			self._scheduleAnnouncement()
		event.Skip()

	def onListKeyDown(self, event):
		code = event.GetKeyCode()
		mode = None
		if event.AltDown():
			pass
		elif event.ControlDown() and not event.ShiftDown() and (code in KEYS_THAT_MOVE or code == wx.WXK_SPACE):
			self._controlKey(code)
			return  # not passed on: Control must move without selecting, and Space must toggle
		elif code in KEYS_THAT_MOVE:
			mode = "multi" if event.ControlDown() or event.ShiftDown() else "time"
		elif code == wx.WXK_SPACE:
			mode = "space"
		if mode:
			self._keyMode = mode
			self._silenceNvda(mode != "time")
			self._previousSelection = set(self._selected())
			wx.CallAfter(self._scheduleAnnouncement)
		event.Skip()

	def _controlKey(self, code):
		"""Control with the arrows, Home, End, Page Up and Page Down moves the cursor without changing the selection.
		Control with Space selects the bookmark the cursor is on, or deselects it if it is selected."""
		count = len(self._entries)
		if not count:
			return
		caret = max(0, min(self._caret(), count - 1))
		self._previousSelection = set(self._selected())
		if code == wx.WXK_SPACE:
			if self.list.IsSelected(caret):
				self.list.Deselect(caret)
			else:
				self.list.Select(caret)
			self._updateButtons()
			mode = "space"
		else:
			target = {
				wx.WXK_UP: caret - 1, wx.WXK_DOWN: caret + 1, wx.WXK_HOME: 0, wx.WXK_END: count - 1,
				wx.WXK_PAGEUP: caret - 10, wx.WXK_PAGEDOWN: caret + 10,
			}[code]
			self._setCaret(max(0, min(target, count - 1)))
			mode = "multi"
		self._keyMode = mode
		self._silenceNvda(True)
		wx.CallAfter(self._scheduleAnnouncement)

	def onCharHook(self, event):
		"""In the list: Enter is Go to bookmark, Delete is Delete selected Bookmarks, Control+A selects all, and
		Alt+Up and Alt+Down move the selected bookmarks."""
		code = event.GetKeyCode()
		if self.FindFocus() is self.list:
			if event.AltDown() and not event.ControlDown() and not event.ShiftDown() and code in (wx.WXK_UP, wx.WXK_DOWN):
				self._reorder(-1 if code == wx.WXK_UP else 1)
				return
			if event.ControlDown() and not event.AltDown() and not event.ShiftDown() and code == ord("A"):
				for index in range(len(self._entries)):
					self.list.Select(index)
				self._updateButtons()
				if self._entries:
					self._stopTimer()
					self._keyMode = "all"
					self._silenceNvda(True)
					self._scheduleAnnouncement()
				return
			if not event.HasModifiers():
				if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
					if len(self._selected()) == 1:
						self.onGoTo(None)
					else:
						ui.message(_("Select a single bookmark to go to it"))
					return
				if code == wx.WXK_DELETE:
					self.onDelete(None)
					return
				if code == wx.WXK_F2:
					self.onEdit(None)
					return
		event.Skip()

	def _reorder(self, direction):
		"""Alt+Up or Alt+Down: moves the selected bookmarks one place, in the file first and then in the list."""
		selected = self._selected()
		if not selected:
			ui.message(_("Select a bookmark first"))
			return
		entries = self._fresh()
		if entries is None:
			return
		count = len(entries)
		moved = list(entries)
		placed = set()
		where = {}
		for index in selected if direction < 0 else reversed(selected):
			target = index + direction
			if 0 <= target < count and target not in placed:
				moved[index], moved[target] = moved[target], moved[index]
				placed.add(target)
				where[index] = target
			else:
				placed.add(index)
				where[index] = index
		if all(where[index] == index for index in selected):
			ui.message(_("Already at the top") if direction < 0 else _("Already at the bottom"))
			return
		if not self._save(moved):
			return
		caret = self._caret()
		now = sorted(where.values())
		self._load(select=now)
		self._setCaret(where.get(caret, now[0]))
		way = _("up") if direction < 0 else _("down")
		if len(now) == 1:
			ui.message(
				_("{name} moved {way} to position {position} of {total}").format(
					name=moved[now[0]][0], way=way, position=now[0] + 1, total=count
				)
			)
		elif len(now) <= 8:
			ui.message(
				_("{count} bookmarks moved {way}, now at positions {positions}").format(
					count=len(now), way=way, positions=", ".join(str(index + 1) for index in now)
				)
			)
		else:
			ui.message(
				_("{count} bookmarks moved {way}, the first now at position {first} and the last at position {last}").format(
					count=len(now), way=way, first=now[0] + 1, last=now[-1] + 1
				)
			)

	# -- the buttons ------------------------------------------------------------------------------------------------------

	def onGoTo(self, event):
		selected = self._selected()
		if len(selected) != 1:
			return
		bookmark = self._entries[selected[0]]
		path = ""
		if bookmark.goWithFile and bookmark.path:
			if _fileExists(bookmark.path):
				path = bookmark.path
			else:
				dialog = FileNotFoundDialog(self)
				try:
					answer = dialog.ShowModal()
				finally:
					dialog.Destroy()
				if answer != wx.ID_YES:
					self.list.SetFocus()
					return
		self.seekTo = bookmark.seconds
		self.loadPath = path
		self._stopTimer()
		self.EndModal(wx.ID_OK)

	def onMove(self, event):
		selected = self._selected()
		if len(selected) != 1:
			return
		position = self._position()
		if position is None:
			return
		entries = self._fresh()
		if entries is None:
			return
		index = selected[0]
		bookmark = entries[index]
		message = _("{name} moved to {time}").format(name=bookmark.name, time=describeTime(position))
		path = bookmark.path
		if bookmark.moveWithFile:
			current = self.appModule.currentFile()
			if current:
				path = current
			else:
				message += " " + _("The file playing could not be identified, so the file recorded was not changed.")
		entries[index] = bookmark._replace(seconds=position, path=path)
		if self._save(entries):
			self._load(select=[index])
			self._setCaret(index)
			self._focusList(index)
			# Said after the list has taken the focus and NVDA has spoken the bookmark's name.
			core.callLater(250, ui.message, message)

	def onEdit(self, event):
		selected = self._selected()
		if len(selected) != 1:
			ui.message(_("Select a single bookmark to edit it"))
			return
		entries = self._fresh()
		if entries is None:
			return
		index = selected[0]
		bookmark = entries[index]
		dialog = AddBookmarkDialog(self, self.appModule, editing=(index, bookmark))
		try:
			if dialog.ShowModal() != wx.ID_OK:
				return
			edited = bookmark._replace(
				name=dialog.name, goWithFile=dialog.goWithFile, moveWithFile=dialog.moveWithFile
			)
			if dialog.seconds is not None:
				edited = edited._replace(seconds=dialog.seconds)
				if dialog.path:
					edited = edited._replace(path=dialog.path)
			moved = dialog.seconds is not None
		finally:
			dialog.Destroy()
		if edited == bookmark:
			return
		entries[index] = edited
		if self._save(entries):
			self._load(select=[index])
			self._setCaret(index)
			self._focusList(index)
			if moved:
				message = _("{name} saved at {time}").format(name=edited.name, time=describeTime(edited.seconds))
			else:
				message = _("{name} saved. Nothing is playing in Winamp, so its position was not changed.").format(
					name=edited.name
				)
			# Said after the list has taken the focus and NVDA has spoken the bookmark's name.
			core.callLater(250, ui.message, message)

	def onDelete(self, event):
		selected = self._selected()
		if not selected:
			return
		entries = self._fresh()
		if entries is None:
			return
		names = [entries[index][0] for index in selected]
		remaining = [entry for index, entry in enumerate(entries) if index not in selected]
		if self._save(remaining):
			newIndex = min(selected[0], len(remaining) - 1) if remaining else None
			self._load(select=[newIndex] if remaining else [])
			if remaining:
				self._setCaret(newIndex)
			self._focusList(newIndex)
			if len(names) == 1:
				message = _("{name} deleted").format(name=names[0])
			else:
				message = _("{count} bookmarks deleted").format(count=len(names))
			# Said after the list has taken the focus and NVDA has spoken the bookmark's name.
			core.callLater(250, ui.message, message)

	def onAdd(self, event):
		dialog = AddBookmarkDialog(self, self.appModule)
		try:
			if dialog.ShowModal() != wx.ID_OK:
				return
			name, seconds, path = dialog.name, dialog.seconds, dialog.path or ""
			goWithFile, moveWithFile = dialog.goWithFile, dialog.moveWithFile
		finally:
			dialog.Destroy()
		entries = self._fresh()
		if entries is None:
			return
		entries.append(Bookmark(name, seconds, path, goWithFile, moveWithFile))
		if self._save(entries):
			index = len(entries) - 1
			self._load(select=[index])
			# The cursor goes to the new bookmark in the list. NVDA speaks its name, then this follows.
			self._setCaret(index)
			self._focusList(index)
			self._stopTimer()
			self._announced = index
			message = _("{name} added at {time}").format(name=name, time=describeTime(seconds))
			if not path:
				message += " " + _("The file playing could not be identified, so no file was recorded.")
			core.callLater(250, ui.message, message)

	def onImport(self, event):
		picker = wx.FileDialog(
			self, _("Import Bookmark file"), wildcard=WILDCARD, style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST
		)
		try:
			if picker.ShowModal() != wx.ID_OK:
				return
			path = picker.GetPath()
		finally:
			picker.Destroy()
		try:
			imported = readFile(path)
		except CorruptFile:
			notice(self, _("That file is not a valid Winamp Access bookmark file, so it can't be imported."))
			return
		except OSError as error:
			notice(self, _("That file could not be read: {error}").format(error=error))
			return
		dialog = ImportChoiceDialog(self)
		try:
			choice = dialog.ShowModal()
		finally:
			dialog.Destroy()
		if choice not in (ImportChoiceDialog.EXISTING, ImportChoiceDialog.REPLACE):
			return
		entries = self._fresh()
		if entries is None:
			return
		combined = entries + imported if choice == ImportChoiceDialog.EXISTING else imported
		if self._save(combined):
			self._load()
			self._focusList()
			core.callLater(250, ui.message, _("{count} bookmarks imported").format(count=len(imported)))

	def _export(self, entries):
		picker = wx.FileDialog(
			self, _("Export bookmarks"), defaultFile=FILE_NAME, wildcard=WILDCARD,
			style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT,
		)
		try:
			if picker.ShowModal() != wx.ID_OK:
				return
			path = picker.GetPath()
		finally:
			picker.Destroy()
		if not path.lower().endswith(".wab"):
			path += ".wab"
		try:
			if os.path.exists(path) and os.path.samefile(path, self.path):
				notice(self, _("Please choose a different location. That is the file the bookmarks are kept in."))
				return
			writeFile(path, entries)
		except OSError as error:
			notice(self, _("The bookmarks could not be exported: {error}").format(error=error))
			return
		ui.message(_("{count} bookmarks exported").format(count=len(entries)))

	def onExport(self, event):
		entries = self._fresh()
		if entries is not None:
			self._export(entries)

	def onExportSelected(self, event):
		selected = self._selected()
		if not selected:
			return
		entries = self._fresh()
		if entries is not None:
			self._export([entries[index] for index in selected])

	def onClose(self, event):
		self._stopTimer()
		self.EndModal(wx.ID_CLOSE)

	def onWindowClose(self, event):
		self._stopTimer()
		event.Skip()


# ----------------------------------------------------------------------------------------------------------------------
# Opening it
# ----------------------------------------------------------------------------------------------------------------------

_open = [False]


def _fileExists(path):
	return "://" in path or os.path.isfile(path)  # an address, such as a stream, can't be checked here


SEEK_TRIES = 30
SEEK_INTERVAL = 100  # ms between tries while Winamp is starting to play


def goTo(appModule, path, seconds):
	"""Goes to a bookmark in Winamp, after the manager has closed. The file is loaded first if there is one. The playlist
	is kept or replaced by that file, as chosen in the Winamp Access settings.
	Playing is started if Winamp is stopped, so that there is something to seek in. Afterwards Winamp plays on or is
	paused, as chosen in the Winamp Access settings."""
	try:
		switched = False
		if path:
			worked, switched = appModule.loadFile(path, keepPlaylist=not settings.get("replacePlaylistOnGoTo"))
			if not worked:
				ui.message(_("The file could not be loaded in Winamp"))
				return
		state = appModule.playState()
		paused = state == 3 and not switched
		if switched or state == 0:
			appModule.startPlayback()
		play = settings.get("playAfterGoTo")
		core.callLater(
			SEEK_INTERVAL if switched or state == 0 else 0, _seekWhenReady, appModule, seconds, paused, play, 0
		)
	except Exception:
		log.error("Winamp Access: could not go to a bookmark", exc_info=True)
		ui.message(_("Winamp could not go to the bookmark. The details are in the NVDA log."))


def _seekWhenReady(appModule, seconds, paused, play, attempt):
	try:
		state = appModule.playState()
		if paused and state == 3:
			if appModule.attemptWithPause(lambda: appModule.jumpTo(seconds * 1000)):
				if play:
					appModule.resumePlayback()
			else:
				ui.message(_("Not playing"))
			return
		if state == 1 and appModule.jumpTo(seconds * 1000):
			if not play:
				appModule.pausePlayback()
				appModule.rememberSeek(seconds * 1000)  # Winamp goes on reporting the old position while paused
			return
		if attempt < SEEK_TRIES:
			core.callLater(SEEK_INTERVAL, _seekWhenReady, appModule, seconds, paused, play, attempt + 1)
		else:
			ui.message(_("Winamp did not start playing, so the position could not be set"))
	except Exception:
		log.error("Winamp Access: could not seek to a bookmark", exc_info=True)


def _showManager(appModule):
	def finished(result, dialog):
		_open[0] = False
		if dialog.seekTo is None:
			return
		# The manager has closed and Winamp has the focus again.
		goTo(appModule, dialog.loadPath, dialog.seekTo)

	try:
		dialog = BookmarksDialog(gui.mainFrame, appModule)
	except Exception:
		_open[0] = False
		log.error("Winamp Access: could not open the Bookmarks manager", exc_info=True)
		ui.message(_("The Bookmarks manager could not be opened. The details are in the NVDA log."))
		return
	gui.runScriptModalDialog(dialog, lambda result: finished(result, dialog))


def openManager(appModule):
	"""Control+Shift+B: makes the bookmark file if there is none, checks it, and opens the Bookmarks manager."""
	if _open[0]:
		return
	path = wabPath()
	try:
		if not os.path.exists(path):
			writeFile(path, [])
		else:
			readFile(path)
	except CorruptFile:
		_open[0] = True

		def answered(result):
			if result != wx.ID_YES:
				_open[0] = False
				return
			try:
				os.remove(path)
				writeFile(path, [])
			except OSError as error:
				_open[0] = False
				ui.message(_("A new bookmark file could not be created: {error}").format(error=error))
				return
			_showManager(appModule)

		gui.runScriptModalDialog(CorruptDialog(gui.mainFrame), answered)
		return
	except OSError as error:
		log.debugWarning("Winamp Access: could not use the bookmark file", exc_info=True)
		ui.message(_("The bookmark file could not be used: {error}").format(error=error))
		return
	_open[0] = True
	_showManager(appModule)

# Winamp Access: quiet NVDA's own speech in the Bookmarks list.
# Copyright (C) 2026 Yamuna Jivana Dasa <ykhandoo@gmail.com>
# This file is covered by the GNU General Public License, version 2 (GPL-2.0).
# See the LICENSE file at https://github.com/ykhandoo108/WinampAccess for the full text.
#
# In the Bookmarks manager, the Control and Shift keys, and Space, are handled by Winamp Access, which speaks whether a
# bookmark is selected or not and how many are selected. NVDA also speaks the items it sees changing, and its speech
# can arrive after ours and replace it. While Winamp Access is dealing with such a key, this keeps NVDA from speaking
# the changes in the Bookmarks list. It does nothing at any other time, and nothing anywhere else.

import time

import globalPluginHandler
import globalVars
from NVDAObjects import NVDAObject


def _quiet(obj):
	try:
		handle = getattr(globalVars, "winampAccessBookmarkList", None)
		if not handle or obj.windowHandle != handle:
			return False
		if not getattr(obj, "IAccessibleChildID", 0):
			return False  # the list itself is announced as usual, only its items are kept quiet
		return time.monotonic() < getattr(globalVars, "winampAccessSilenceUntil", 0)
	except Exception:
		return False


class _QuietBookmark(NVDAObject):

	def reportFocus(self):
		if not _quiet(self):
			super().reportFocus()

	def _event(self, name):
		if _quiet(self):
			return
		method = getattr(super(), name, None)
		if method:
			method()

	def event_stateChange(self):
		self._event("event_stateChange")

	def event_selection(self):
		self._event("event_selection")

	def event_selectionAdd(self):
		self._event("event_selectionAdd")

	def event_selectionRemove(self):
		self._event("event_selectionRemove")


class GlobalPlugin(globalPluginHandler.GlobalPlugin):

	def chooseNVDAObjectOverlayClasses(self, obj, clsList):
		if getattr(globalVars, "winampAccessBookmarkList", None) and _quiet_candidate(obj):
			clsList.insert(0, _QuietBookmark)


def _quiet_candidate(obj):
	try:
		return obj.windowHandle == globalVars.winampAccessBookmarkList and bool(getattr(obj, "IAccessibleChildID", 0))
	except Exception:
		return False

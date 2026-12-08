# Winamp Access: a question in a read-only text field, with OK and Cancel buttons.
# Copyright (C) 2026 Yamuna Jivana Dasa <ykhandoo@gmail.com>
# This file is covered by the GNU General Public License, version 2 (GPL-2.0).
# See the LICENSE file at https://github.com/ykhandoo108/WinampAccess for the full text.

import gui
import wx


class ConfirmDialog(wx.Dialog):

	def __init__(self, parent, title, text):
		super().__init__(parent, title=title)
		sizer = wx.BoxSizer(wx.VERTICAL)
		self.field = wx.TextCtrl(self, value=text, style=wx.TE_MULTILINE | wx.TE_READONLY, size=(520, 150))
		sizer.Add(self.field, flag=wx.ALL | wx.EXPAND, border=12)
		sizer.Add(self.CreateButtonSizer(wx.OK | wx.CANCEL), flag=wx.ALL | wx.ALIGN_RIGHT, border=12)
		self.SetSizerAndFit(sizer)
		self.CentreOnScreen()
		self.field.SetFocus()


def confirm(title, text, callback):
	"""Shows a question and calls callback(True) if OK is chosen, or callback(False) otherwise."""
	dialog = ConfirmDialog(gui.mainFrame, title, text)
	gui.runScriptModalDialog(dialog, lambda result: callback(result == wx.ID_OK))

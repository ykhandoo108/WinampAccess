# Winamp Access: everything that reaches into windows owned by another program lives here.
# Copyright (C) 2026 Yamuna Jivana Dasa <ykhandoo@gmail.com>
# This file is covered by the GNU General Public License, version 2 (GPL-2.0).
# See the LICENSE file at https://github.com/ykhandoo108/WinampAccess for the full text.
#
# Messages that wait for an answer are sent with a time limit, so a program that has stopped responding can't freeze NVDA.
# Messages that might open a dialog are posted instead of sent, because sending them would wait until the dialog is closed.

import ctypes
import struct
import time
from ctypes import wintypes

import winKernel

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

_ENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
_user32.EnumWindows.argtypes = (_ENUMPROC, wintypes.LPARAM)
_user32.EnumChildWindows.argtypes = (wintypes.HWND, _ENUMPROC, wintypes.LPARAM)
_user32.SendMessageTimeoutW.argtypes = (
	wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM, wintypes.UINT, wintypes.UINT,
	ctypes.POINTER(ctypes.c_ssize_t),
)
_user32.SendMessageTimeoutW.restype = ctypes.c_ssize_t
_user32.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
_user32.PostMessageW.restype = wintypes.BOOL
_user32.GetClassNameW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
_user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
_user32.IsWindowVisible.argtypes = (wintypes.HWND,)
_user32.IsWindow.argtypes = (wintypes.HWND,)
_user32.IsWindowUnicode.argtypes = (wintypes.HWND,)
_user32.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
_user32.GetAncestor.restype = wintypes.HWND
_user32.GetDlgCtrlID.argtypes = (wintypes.HWND,)
_user32.GetWindowLongW.argtypes = (wintypes.HWND, ctypes.c_int)
_user32.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
_user32.SetWindowPos.argtypes = (
	wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT,
)
_user32.MonitorFromWindow.argtypes = (wintypes.HWND, wintypes.DWORD)
_user32.MonitorFromWindow.restype = wintypes.HANDLE
_user32.SetForegroundWindow.argtypes = (wintypes.HWND,)
_kernel32.IsWow64Process.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL))

WM_CLOSE = 0x0010
WM_COMMAND = 0x0111
WM_GETTEXT = 0x000D
WM_GETTEXTLENGTH = 0x000E
BM_GETCHECK = 0x00F0
BM_CLICK = 0x00F5
LB_SETCURSEL = 0x0186
LB_GETCOUNT = 0x018B
LB_GETTEXT = 0x0189
CB_GETCOUNT = 0x0146
CB_GETCURSEL = 0x0147
CB_GETLBTEXT = 0x0148
CB_SETCURSEL = 0x014E
LVM_GETITEMCOUNT = 0x1004
LVM_SETITEMSTATE = 0x102B
LVM_GETITEMTEXTW = 0x1073
LVM_GETITEMTEXTA = 0x102D
TVM_EXPAND = 0x1102
TVM_GETNEXTITEM = 0x110A
TVM_SELECTITEM = 0x110B
TVM_GETITEMW = 0x113E
TVM_GETITEMA = 0x110C
TVE_EXPAND = 2
TVGN_NEXT, TVGN_CHILD, TVGN_ROOT, TVGN_CARET = 1, 4, 0, 9
TVIF_TEXT, TVIF_HANDLE, TVIF_CHILDREN = 0x1, 0x10, 0x40
LVIF_TEXT, LVIF_STATE = 0x1, 0x8
LVIS_SELECTED_AND_FOCUSED = 0x3
GWL_STYLE = -16
SMTO_ABORTIFHUNG = 0x0002
SWP_NOZORDER, SWP_NOACTIVATE = 0x0004, 0x0010
MONITOR_DEFAULTTONEAREST = 2

SEND_TIMEOUT = 1500  # ms
TEXT_BYTES = 512  # room for 256 characters


def _signed32(value):
	value &= 0xFFFFFFFF
	return value - 0x100000000 if value & 0x80000000 else value


# -- windows -------------------------------------------------------------------------------------------------------------

def _enumerate(parent=None):
	found = []

	def callback(hwnd, lparam):
		found.append(hwnd)
		return True

	procedure = _ENUMPROC(callback)
	if parent is None:
		_user32.EnumWindows(procedure, 0)
	else:
		_user32.EnumChildWindows(parent, procedure, 0)
	return found


def process_of(hwnd):
	pid = wintypes.DWORD()
	_user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
	return pid.value


def top_windows(pid):
	"""The visible top-level windows of a program."""
	return [h for h in _enumerate() if _user32.IsWindowVisible(h) and process_of(h) == pid]


def descendants(hwnd):
	return _enumerate(hwnd)


def exists(hwnd):
	return bool(hwnd) and bool(_user32.IsWindow(hwnd))


def is_visible(hwnd):
	return bool(_user32.IsWindowVisible(hwnd))


def class_name(hwnd):
	buffer = ctypes.create_unicode_buffer(256)
	_user32.GetClassNameW(hwnd, buffer, 256)
	return buffer.value


def control_id(hwnd):
	return _user32.GetDlgCtrlID(hwnd)


def find_child(hwnd, wanted_class):
	"""The first window inside hwnd of the given class, or None."""
	for child in descendants(hwnd):
		if class_name(child) == wanted_class:
			return child
	return None


def send(hwnd, message, wparam=0, lparam=0):
	"""Sends a message and waits for the answer, for at most SEND_TIMEOUT ms. The answer is a signed number."""
	result = ctypes.c_ssize_t(0)
	ok = _user32.SendMessageTimeoutW(
		hwnd, message, wparam, lparam, SMTO_ABORTIFHUNG, SEND_TIMEOUT, ctypes.byref(result)
	)
	if not ok:
		raise OSError("The window did not answer message 0x%X" % message)
	return result.value


def post(hwnd, message, wparam=0, lparam=0):
	_user32.PostMessageW(hwnd, message, wparam, lparam)


def close(hwnd):
	post(hwnd, WM_CLOSE)


def text(hwnd):
	length = max(0, min(1024, send(hwnd, WM_GETTEXTLENGTH)))
	buffer = ctypes.create_unicode_buffer(length + 2)
	send(hwnd, WM_GETTEXT, length + 1, ctypes.addressof(buffer))
	return buffer.value


def foreground_window():
	"""The window that is active now, or 0."""
	return _user32.GetForegroundWindow()


def foreground(hwnd):
	_user32.SetForegroundWindow(hwnd)


# -- position and size ---------------------------------------------------------------------------------------------------

def get_rect(hwnd):
	"""(left, top, width, height) in screen pixels."""
	rect = wintypes.RECT()
	_user32.GetWindowRect(hwnd, ctypes.byref(rect))
	return rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top


class _MonitorInfo(ctypes.Structure):
	_fields_ = [
		("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD),
	]


_user32.GetMonitorInfoW.argtypes = (wintypes.HANDLE, ctypes.POINTER(_MonitorInfo))


def work_area(hwnd):
	"""(left, top, width, height) of the part of the screen a window may use, on the screen the window is on."""
	monitor = _user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
	info = _MonitorInfo()
	info.cbSize = ctypes.sizeof(info)
	if not monitor or not _user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
		return None
	work = info.rcWork
	return work.left, work.top, work.right - work.left, work.bottom - work.top


def move(hwnd, left, top, width, height):
	_user32.SetWindowPos(hwnd, None, left, top, width, height, SWP_NOZORDER | SWP_NOACTIVATE)


# -- memory inside the other program ----------------------------------------------------------------------------------

class Remote(object):
	"""A block of memory inside another program, for the messages that pass a pointer. Use it in a with statement."""

	def __init__(self, pid, size):
		self._handle = winKernel.openProcess(
			winKernel.PROCESS_VM_OPERATION | winKernel.PROCESS_VM_READ | winKernel.PROCESS_VM_WRITE, False, pid
		)
		self._size = size
		self.address = 0
		flag = wintypes.BOOL()
		_kernel32.IsWow64Process(self._handle, ctypes.byref(flag))
		if not (flag.value or struct.calcsize("P") == 4):
			winKernel.closeHandle(self._handle)
			raise OSError("Only 32 bit versions of Winamp are supported")
		self.address = winKernel.virtualAllocEx(
			self._handle, None, size, winKernel.MEM_COMMIT, winKernel.PAGE_READWRITE
		)

	def __enter__(self):
		return self

	def __exit__(self, *exceptionInfo):
		try:
			winKernel.virtualFreeEx(self._handle, self.address, 0, winKernel.MEM_RELEASE)
		finally:
			winKernel.closeHandle(self._handle)

	def write(self, data):
		buffer = ctypes.create_string_buffer(bytes(data), len(data))
		winKernel.writeProcessMemory(self._handle, self.address, ctypes.byref(buffer), len(data), None)

	def read(self, size=None):
		size = size or self._size
		buffer = ctypes.create_string_buffer(size)
		winKernel.readProcessMemory(self._handle, self.address, ctypes.byref(buffer), size, None)
		return buffer.raw


def read_remote_string(pid, address, unicode, limit=2080):
	"""Text at an address inside another program, such as the file name Winamp hands back as a pointer."""
	handle = winKernel.openProcess(winKernel.PROCESS_VM_READ, False, pid)
	try:
		read_memory = _kernel32.ReadProcessMemory
		read_memory.argtypes = (
			wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t),
		)
		read_memory.restype = wintypes.BOOL
		data = b""
		while len(data) < limit:
			where = address + len(data)
			size = min(256, 4096 - where % 4096)  # never across a page, which may not be readable
			buffer = ctypes.create_string_buffer(size)
			count = ctypes.c_size_t()
			if not read_memory(handle, where, buffer, size, ctypes.byref(count)) or not count.value:
				break
			data += buffer.raw[:count.value]
			if unicode:
				if any(data[i:i + 2] == b"\x00\x00" for i in range(0, len(data) - 1, 2)):
					break
			elif b"\x00" in data:
				break
		return _decode(data, unicode)
	finally:
		winKernel.closeHandle(handle)


class _CopyData(ctypes.Structure):
	_fields_ = (("dwData", ctypes.c_size_t), ("cbData", wintypes.DWORD), ("lpData", ctypes.c_void_p))


WM_COPYDATA = 0x004A


def send_text(hwnd, identifier, text):
	"""Sends text to a window in another program as a WM_COPYDATA message. Returns True if the window took it."""
	buffer = ctypes.create_unicode_buffer(text)
	data = _CopyData(identifier, (len(text) + 1) * 2, ctypes.cast(buffer, ctypes.c_void_p))
	result = ctypes.c_ssize_t()
	done = _user32.SendMessageTimeoutW(
		hwnd, WM_COPYDATA, 0, ctypes.addressof(data), SMTO_ABORTIFHUNG, SEND_TIMEOUT, ctypes.byref(result)
	)
	return bool(done)


def is_unicode(hwnd):
	return bool(_user32.IsWindowUnicode(hwnd))


def _decode(raw, unicode):
	"""Text that another program wrote into our buffer. Whether it is Unicode or ANSI depends on how its window was made."""
	if unicode:
		return raw.decode("utf-16-le", "ignore").split("\x00", 1)[0]
	return raw.split(b"\x00", 1)[0].decode("mbcs", "ignore")


# -- tree views ------------------------------------------------------------------------------------------------------------

# A TVITEMW in a 32 bit program: mask, item, state, state mask, text pointer, text size, two images, children, lParam.
_TVITEM = "<IIIIIiiiiI"
_TEXT_OFFSET = 64


def tree_select(tree, pid, matches):
	"""Selects the first item in a tree view whose text satisfies matches(text), opening branches on the way.
	Returns the item's text, or None if there is no such item."""
	unicode = is_unicode(tree)
	with Remote(pid, _TEXT_OFFSET + TEXT_BYTES) as remote:

		def describe(item):
			remote.write(
				struct.pack(
					_TVITEM, TVIF_TEXT | TVIF_HANDLE | TVIF_CHILDREN, item, 0, 0,
					remote.address + _TEXT_OFFSET, TEXT_BYTES // 2 if unicode else TEXT_BYTES, 0, 0, 0, 0,
				)
			)
			send(tree, TVM_GETITEMW if unicode else TVM_GETITEMA, 0, remote.address)
			raw = remote.read()
			children = struct.unpack_from("<i", raw, 32)[0]
			return _decode(raw[_TEXT_OFFSET:], unicode), children

		def search(item, depth):
			while item and depth < 8:
				label, children = describe(item)
				if matches(label):
					send(tree, TVM_SELECTITEM, TVGN_CARET, item)
					return label
				if children:
					send(tree, TVM_EXPAND, TVE_EXPAND, item)
					found = search(send(tree, TVM_GETNEXTITEM, TVGN_CHILD, item) & 0xFFFFFFFF, depth + 1)
					if found is not None:
						return found
				item = send(tree, TVM_GETNEXTITEM, TVGN_NEXT, item) & 0xFFFFFFFF
			return None

		return search(send(tree, TVM_GETNEXTITEM, TVGN_ROOT, 0) & 0xFFFFFFFF, 0)


# -- lists --------------------------------------------------------------------------------------------------------------------

def list_kind(hwnd):
	""""listbox" or "listview" for those kinds of window, otherwise None."""
	name = class_name(hwnd).lower()
	if name == "listbox":
		return "listbox"
	if name == "syslistview32":
		return "listview"
	return None


def list_texts(hwnd, pid):
	kind = list_kind(hwnd)
	unicode = is_unicode(hwnd)
	texts = []
	with Remote(pid, 64 + TEXT_BYTES) as remote:
		if kind == "listbox":
			for index in range(max(0, _signed32(send(hwnd, LB_GETCOUNT)))):
				remote.write(bytes(TEXT_BYTES))
				send(hwnd, LB_GETTEXT, index, remote.address)
				texts.append(_decode(remote.read(), unicode))
		elif kind == "listview":
			for index in range(max(0, _signed32(send(hwnd, LVM_GETITEMCOUNT)))):
				# A 32 bit LVITEM: mask, item, sub item, state, state mask, text pointer, text size, image, lParam.
				remote.write(
					struct.pack(
						"<IiiIIIiiI", LVIF_TEXT, index, 0, 0, 0, remote.address + 64,
						TEXT_BYTES // 2 if unicode else TEXT_BYTES, 0, 0,
					)
					+ bytes(TEXT_BYTES + 28)
				)
				send(hwnd, LVM_GETITEMTEXTW if unicode else LVM_GETITEMTEXTA, index, remote.address)
				texts.append(_decode(remote.read()[64:], unicode))
	return texts


def list_select(hwnd, parent, pid, index):
	"""Selects an item in a list, in the way that makes the program react as if the user had chosen it."""
	kind = list_kind(hwnd)
	if kind == "listbox":
		send(hwnd, LB_SETCURSEL, index, 0)
		post(parent, WM_COMMAND, (1 << 16) | (control_id(hwnd) & 0xFFFF), hwnd)  # LBN_SELCHANGE
	elif kind == "listview":
		with Remote(pid, 64) as remote:
			remote.write(struct.pack("<IiiIIIiiI", LVIF_STATE, index, 0, LVIS_SELECTED_AND_FOCUSED, 3, 0, 0, 0, 0))
			send(hwnd, LVM_SETITEMSTATE, index, remote.address)


# -- combo boxes and buttons -----------------------------------------------------------------------------------------------

def combo_current(hwnd):
	return _signed32(send(hwnd, CB_GETCURSEL))


def combo_choose(hwnd, parent, score):
	"""Chooses the entry of a combo box that score(text) rates highest, if any is rated above 0, and returns its text.
	Each entry is tried in turn and read back from the combo box itself, so no text has to be fetched from inside the
	other program. The program is told of the choice only if it is different from what was chosen before."""
	original = combo_current(hwnd)
	best = None
	for index in range(max(0, _signed32(send(hwnd, CB_GETCOUNT)))):
		send(hwnd, CB_SETCURSEL, index, 0)
		label = text(hwnd)
		rating = score(label)
		if rating > 0 and (best is None or rating > best[0]):
			best = (rating, index, label)
	if best is None:
		send(hwnd, CB_SETCURSEL, original, 0)
		return None
	send(hwnd, CB_SETCURSEL, best[1], 0)
	if best[1] != original:
		post(parent, WM_COMMAND, (1 << 16) | (control_id(hwnd) & 0xFFFF), hwnd)  # CBN_SELCHANGE
	return best[2]


def button_kind(hwnd):
	""""push", "checkbox" or "radio", or None for anything else."""
	style = _user32.GetWindowLongW(hwnd, GWL_STYLE) & 0xF
	if style in (0, 1):
		return "push"
	if style in (2, 3, 5, 6):
		return "checkbox"
	if style in (4, 9):
		return "radio"
	return None


def button_checked(hwnd):
	return send(hwnd, BM_GETCHECK) == 1


def click(hwnd):
	post(hwnd, BM_CLICK)


# -- keyboard focus ----------------------------------------------------------------------------------------------------------

WM_NEXTDLGCTL = 0x0028
TBM_GETPOS = 0x0400
TBM_GETRANGEMIN = 0x0401
TBM_GETRANGEMAX = 0x0402
TBM_SETPOS = 0x0405
TBS_VERT = 0x0002
WM_HSCROLL = 0x0114
WM_VSCROLL = 0x0115
TB_THUMBPOSITION = 4
TB_ENDTRACK = 8
GA_ROOT = 2


def root_window(hwnd):
	"""The top-level window that a control is in."""
	return _user32.GetAncestor(hwnd, GA_ROOT) or None


def root_title(hwnd):
	"""The title of the top-level window that a control is in, or "" if it can't be read."""
	try:
		root = root_window(hwnd)
		return text(root) if root else ""
	except OSError:
		return ""


def trackbar_range(hwnd):
	return send(hwnd, TBM_GETRANGEMIN), send(hwnd, TBM_GETRANGEMAX)


def trackbar_set(hwnd, parent, pos):
	"""Moves a slider and tells the window that owns it, as the mouse would."""
	send(hwnd, TBM_SETPOS, 1, pos)
	message = WM_VSCROLL if _user32.GetWindowLongW(hwnd, GWL_STYLE) & TBS_VERT else WM_HSCROLL
	send(parent, message, ((pos & 0xFFFF) << 16) | TB_THUMBPOSITION, hwnd)
	send(parent, message, TB_ENDTRACK, hwnd)


def focus_control(dialog, control):
	"""Puts the keyboard focus on a control in another program's dialog, in the way the dialog's own Tab key would."""
	send(dialog, WM_NEXTDLGCTL, control, 1)


# -- for troubleshooting ----------------------------------------------------------------------------------------------------

def dump(pid, limit=80):
	"""A description of a program's windows and what is in them, for the NVDA log."""
	lines = []
	for top in top_windows(pid):
		lines.append("window %s class=%r title=%r" % (hex(top), class_name(top), _safe_text(top)))
		for child in descendants(top):
			if len(lines) >= limit:
				lines.append("...")
				return "\n".join(lines)
			if is_visible(child):
				lines.append("    %s class=%r text=%r" % (hex(child), class_name(child), _safe_text(child)))
	return "\n".join(lines)


def _safe_text(hwnd):
	try:
		return text(hwnd)
	except OSError:
		return "?"

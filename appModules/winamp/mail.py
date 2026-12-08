# Winamp Access: writing an e-mail to the developer.
# Copyright (C) 2026 Yamuna Jivana Dasa <ykhandoo@gmail.com>
# This file is covered by the GNU General Public License, version 2 (GPL-2.0).
# See the LICENSE file at https://github.com/ykhandoo108/WinampAccess for the full text.

import os
import re
import subprocess
from urllib.parse import quote

from logHandler import log

DEVELOPER_ADDRESS = "ykhandoo@gmail.com"
SUBJECT = "Winamp Access Support"


def mailtoUrl():
	return "mailto:%s?subject=%s" % (DEVELOPER_ADDRESS, quote(SUBJECT))


def _defaultValue(root, path):
	import winreg
	try:
		return winreg.QueryValue(root, path) or ""
	except OSError:
		return ""


def findClients():
	"""The e-mail programs Windows knows about, as a list of (name, command) pairs.
	The command is how the program is started to write a message, or "" if that isn't known."""
	import winreg
	found = {}
	places = (
		(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Clients\Mail"),
		(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Clients\Mail"),
		(winreg.HKEY_CURRENT_USER, r"SOFTWARE\Clients\Mail"),
	)
	for root, path in places:
		try:
			key = winreg.OpenKey(root, path)
		except OSError:
			continue
		with key:
			index = 0
			while True:
				try:
					subKey = winreg.EnumKey(key, index)
				except OSError:
					break
				index += 1
				base = path + "\\" + subKey
				name = _defaultValue(root, base) or subKey
				command = _defaultValue(root, base + r"\Protocols\mailto\shell\open\command")
				if name not in found or (command and not found[name]):
					found[name] = command
	return sorted(found.items())


# Windows lists web browsers among the programs that can open an address, but they only open their start page.
BROWSER_WORDS = (
	"chrome", "msedge", "edge", "firefox", "iexplore", "internet explorer", "opera", "brave", "vivaldi", "browser",
	"safari", "waterfox", "librewolf", "maxthon", "seamonkey", "yandex", "chromium",
)
BROWSER_PROGRAMS = (
	"chrome.exe", "msedge.exe", "firefox.exe", "iexplore.exe", "opera.exe", "opera_gx.exe", "brave.exe", "vivaldi.exe",
	"safari.exe", "waterfox.exe", "librewolf.exe", "maxthon.exe", "seamonkey.exe", "browser.exe", "chromium.exe",
)


class NoMailProgram(Exception):
	"""Raised when the only thing that would open the message is a web browser."""


def _programOf(command):
	"""The file name of the program in a command such as '"C:\\Program Files\\X\\x.exe" "%1"', in lower case."""
	match = re.search(r'([^\\/"\s]+\.exe)', command or "", re.IGNORECASE)
	return match.group(1).lower() if match else ""


def isBrowser(name, command):
	program = _programOf(command)
	lowered = ("%s %s" % (name, program)).lower()
	return program in BROWSER_PROGRAMS or any(word in lowered for word in BROWSER_WORDS)


def defaultHandlerIsBrowser():
	"""Whether the program Windows would use for a mailto: address is a web browser. False if that can't be found out."""
	import winreg
	try:
		with winreg.OpenKey(
			winreg.HKEY_CURRENT_USER,
			r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\mailto\UserChoice",
		) as key:
			progId = winreg.QueryValueEx(key, "ProgId")[0]
		command = _defaultValue(winreg.HKEY_CLASSES_ROOT, progId + r"\shell\open\command")
		return isBrowser(progId, command)
	except OSError:
		pass
	command = _defaultValue(winreg.HKEY_CLASSES_ROOT, r"mailto\shell\open\command")
	return bool(command) and isBrowser("", command)


def findMailPrograms():
	"""The e-mail programs on the computer, leaving out web browsers."""
	programs = []
	for name, command in findClients():
		if isBrowser(name, command):
			log.debug("Winamp Access: leaving out %r (%r) because it is a web browser" % (name, command))
		else:
			programs.append((name, command))
	return programs


def gmailUrl():
	"""The address of a new message to the developer in Gmail, for use in a web browser."""
	return "https://mail.google.com/mail/?view=cm&fs=1&to=%s&su=%s" % (quote(DEVELOPER_ADDRESS), quote(SUBJECT))


def write(command=None):
	"""Opens a new message to the developer. With a command from findClients() that program is used.
	Otherwise Windows' default e-mail program is used, unless that is a web browser, which raises NoMailProgram."""
	url = mailtoUrl()
	if command and "%1" in command and not isBrowser("", command):
		try:
			subprocess.Popen(command.replace("%1", url))
			return
		except OSError:
			log.debugWarning("Winamp Access: could not start %s" % command, exc_info=True)
	if defaultHandlerIsBrowser():
		raise NoMailProgram()
	os.startfile(url)

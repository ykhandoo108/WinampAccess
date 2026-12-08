# Winamp Access - install tasks.
# Copyright (C) 2026 Yamuna Jivana Dasa <ykhandoo@gmail.com>
# This file is covered by the GNU General Public License, version 2 (GPL-2.0).
# See the LICENSE file at https://github.com/ykhandoo108/WinampAccess for the full text.
#
# Before installing, this checks whether any other add-on that has something to do with Winamp is present,
# because two add-ons providing a Winamp app module conflict with each other.
# If one is found, the user is told exactly which add-on it is and is offered to have it uninstalled.
# If the user declines, or it cannot be uninstalled from here, installation is cancelled before anything is changed.

import os
import threading
import time

import addonHandler
import wx
from logHandler import log

addonHandler.initTranslation()

# The internal name of this add-on, as written in manifest.ini. An add-on with this name is this add-on itself
# (for example an earlier version being updated) and never counts as a conflict.
OWN_NAME = "WinampAccess"
KEYWORD = "winamp"
CAPTION = "Winamp Access"


class InstallationCancelled(Exception):
	"""Raised to make NVDA stop installing this add-on and discard it, leaving the system as it was."""


def _manifestValue(addon, key):
	try:
		value = addon.manifest.get(key, "")
	except Exception:
		try:
			value = addon.manifest[key]
		except Exception:
			value = ""
	return str(value) if value else ""


def _isPendingRemove(addon):
	try:
		return bool(addon.isPendingRemove)
	except Exception:
		return False


def findConflictingAddons():
	"""Returns the installed add-ons, other than this one, whose name, summary or description mention Winamp
	and that are not already scheduled for removal."""
	conflicts = []
	for addon in addonHandler.getAvailableAddons():
		try:
			name = _manifestValue(addon, "name") or str(getattr(addon, "name", ""))
			if name.lower() == OWN_NAME.lower():
				continue
			if _isPendingRemove(addon):
				continue
			searchText = " ".join((
				name,
				_manifestValue(addon, "summary"),
				_manifestValue(addon, "description"),
				str(getattr(addon, "path", "")).replace("\\", "/").rsplit("/", 1)[-1],
			)).lower()
			if KEYWORD in searchText:
				conflicts.append(addon)
		except Exception:
			log.error("Winamp Access: could not examine an installed add-on", exc_info=True)
	return conflicts


def _describeAddon(addon):
	name = _manifestValue(addon, "name") or str(getattr(addon, "name", ""))
	summary = _manifestValue(addon, "summary") or name
	version = _manifestValue(addon, "version")
	text = '"%s" (internal name: %s' % (summary, name)
	if version:
		text += ", version %s" % version
	return text + ")"


def _displayName(addon):
	"""The name of an add-on as users know it, for example Extended Winamp."""
	return _manifestValue(addon, "summary") or _manifestValue(addon, "name") or str(getattr(addon, "name", ""))


def _conflictQuestion(conflicts):
	"""The question asked when other add-ons that provide Winamp support are installed. Each add-on is named, and a comma
	follows each name so that a screen reader pauses after it."""
	if len(conflicts) == 1:
		name = _displayName(conflicts[0])
		return (
			"Winamp Access, the add-on you are installing, and %(name)s, an add-on already installed, "
			"both provide Winamp support, so they cannot work together.\n\n"
			"Choose Yes only if you want the extended accessibility features of Winamp Access. "
			"Then %(name)s, your current Winamp add-on, will be removed when NVDA restarts, "
			"and Winamp Access, instead, will be installed.\n\n"
			"Choose No to keep %(name)s, and Winamp Access will not be installed. Nothing will change."
		) % {"name": name}
	listing = "\n".join(" - " + _displayName(a) for a in conflicts)
	return (
		"Winamp Access, the add-on you are installing, and the following add-ons, already installed, "
		"all provide Winamp support, so they cannot work together:\n\n%s\n\n"
		"Choose Yes only if you want the extended accessibility features of Winamp Access. "
		"Then the add-ons listed above, your current Winamp add-ons, will be removed when NVDA restarts, "
		"and Winamp Access, instead, will be installed.\n\n"
		"Choose No to keep the add-ons listed above, and Winamp Access will not be installed. Nothing will change."
	) % listing


def _runOnMainThread(func, startTimeout=10):
	"""Runs func on NVDA's GUI thread and waits for its result.
	NVDA may call installTasks from a background thread, but dialogs must be shown from the GUI thread.
	Returns (True, result), or (False, None) if the GUI thread did not respond, in which case func never runs."""
	if threading.current_thread() is threading.main_thread():
		return True, func()
	started = threading.Event()
	done = threading.Event()
	state = {"cancelled": False}
	box = {}

	def runner():
		if state["cancelled"]:
			return
		started.set()
		try:
			box["result"] = func()
		except Exception as e:
			box["error"] = e
		finally:
			done.set()

	wx.CallAfter(runner)
	if not started.wait(startTimeout):
		state["cancelled"] = True
		return False, None
	done.wait()
	if "error" in box:
		raise box["error"]
	return True, box.get("result")


def _showMessage(message, style):
	import gui
	try:
		from gui.message import messageBox
	except ImportError:
		messageBox = gui.messageBox
	return messageBox(message, CAPTION, style)


def _manualInstructions(addonList):
	return (
		"To install Winamp Access, first uninstall the following add-on%s:\n\n%s\n\n"
		"Open the NVDA menu, then Tools, then Add-on Store (or Manage add-ons in older versions of NVDA), "
		"select the add-on, and choose Remove. Restart NVDA, then open the Winamp Access file again to install it."
	) % ("s" if len(addonList) > 1 else "", "\n".join(" - " + _describeAddon(a) for a in addonList))


def _resolveConflicts(conflicts):
	"""Runs on the GUI thread. Returns True if installation may go ahead, False if it must be cancelled."""
	question = _conflictQuestion(conflicts)
	answer = _showMessage(question, wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING)
	if answer != wx.YES:
		_showMessage(
			"Winamp Access was not installed. No changes have been made to your system.\n\n" + _manualInstructions(conflicts),
			wx.OK | wx.ICON_INFORMATION,
		)
		return False
	removed = []
	for addon in conflicts:
		try:
			addon.requestRemove()
			if not _isPendingRemove(addon):
				raise RuntimeError("the add-on is not marked for removal")
		except Exception:
			log.error("Winamp Access: could not uninstall %s" % _describeAddon(addon), exc_info=True)
			leftover = [a for a in conflicts if a not in removed]
			message = (
				"Winamp Access was not installed. %s could not be uninstalled from here.\n\n" % _describeAddon(addon)
			)
			if removed:
				message += (
					"These add-ons were already scheduled for removal when NVDA restarts:\n%s\n\n"
					% "\n".join(" - " + _describeAddon(a) for a in removed)
				)
			message += _manualInstructions(leftover)
			_showMessage(message, wx.OK | wx.ICON_ERROR)
			return False
		removed.append(addon)
	return True


def onInstall():
	conflicts = findConflictingAddons()
	if not conflicts:
		return
	log.info("Winamp Access: conflicting add-ons found: %s" % ", ".join(_describeAddon(a) for a in conflicts))
	responded, proceed = _runOnMainThread(lambda: _resolveConflicts(conflicts))
	if not responded:
		log.error("Winamp Access: could not ask about conflicting add-ons, cancelling installation")
		raise InstallationCancelled(
			"Winamp Access was not installed and no changes were made, because a conflicting Winamp add-on is installed: %s"
			% ", ".join(_describeAddon(a) for a in conflicts)
		)
	if not proceed:
		raise InstallationCancelled("Winamp Access was not installed. No changes were made.")


# ----------------------------------------------------------------------------------------------------------------------
# Uninstalling
# ----------------------------------------------------------------------------------------------------------------------
# The bookmarks (WinampAccess.wab) and the Winamp Access settings are kept in NVDA's user configuration, outside the
# add-on's own folder, so removing the add-on does not remove them. The user is asked about each, and when the answer
# is no, or when the question cannot be asked, nothing is deleted.
#
# NVDA calls onUninstall while it is starting, before its interface exists, when no dialog can be shown or spoken.
# So onUninstall only starts a short wait, and the questions are asked once NVDA's interface is up.

BOOKMARK_FILE = "WinampAccess.wab"
# The settings section in nvda.ini and in the configuration profiles. The second spelling is an earlier one.
SETTINGS_SECTIONS = ("WinampAccess", "winampAccess")
INTERFACE_WAIT_SECONDS = 300  # how long to wait for NVDA's interface before giving up
SETTLE_SECONDS = 3  # a moment for NVDA to finish starting, so that the question is spoken


def _bookmarkPaths():
	import globalVars
	base = os.path.join(globalVars.appArgs.configPath, BOOKMARK_FILE)
	return [path for path in (base, base + ".tmp") if os.path.exists(path)]


def _sectionsIn(profile):
	return [name for name in SETTINGS_SECTIONS if name in profile]


def _unloadedProfileFiles(loadedProfiles):
	"""The files of the configuration profiles that are not loaded now, which is every profile except the base
	configuration and the ones that are active."""
	import globalVars
	loaded = set()
	for profile in loadedProfiles:
		fileName = getattr(profile, "filename", None)
		if fileName:
			loaded.add(os.path.normcase(os.path.abspath(fileName)))
	folder = os.path.join(globalVars.appArgs.configPath, "profiles")
	try:
		names = sorted(os.listdir(folder))
	except OSError:
		return []
	paths = []
	for name in names:
		path = os.path.join(folder, name)
		if name.lower().endswith(".ini") and os.path.normcase(os.path.abspath(path)) not in loaded:
			paths.append(path)
	return paths


def _readProfileFile(path):
	import configobj
	return configobj.ConfigObj(path, indent_type="\t", encoding="UTF-8")


def _hasSettings():
	import config
	if any(_sectionsIn(profile) for profile in config.conf.profiles):
		return True
	for path in _unloadedProfileFiles(config.conf.profiles):
		try:
			if _sectionsIn(_readProfileFile(path)):
				return True
		except Exception:
			log.debugWarning("Winamp Access: could not read the configuration profile %s" % path, exc_info=True)
	return False


def _removeBookmarks():
	for path in _bookmarkPaths():
		try:
			os.remove(path)
		except OSError:
			log.error("Winamp Access: could not delete %s" % path, exc_info=True)


def _removeSettings():
	"""Removes the Winamp Access settings from the base configuration (nvda.ini) and from every configuration profile.
	The configuration that NVDA has loaded is changed in memory and saved, because NVDA would otherwise write it back
	when it closes. The other profiles are changed in their files."""
	import config
	loaded = list(config.conf.profiles)
	for index, profile in enumerate(loaded):
		names = _sectionsIn(profile)
		if not names:
			continue
		for name in names:
			del profile[name]
		if index > 0:
			try:
				profile.write()
			except Exception:
				log.error("Winamp Access: could not save a configuration profile", exc_info=True)
	config.conf.save()
	for path in _unloadedProfileFiles(loaded):
		try:
			profile = _readProfileFile(path)
			names = _sectionsIn(profile)
			if not names:
				continue
			for name in names:
				del profile[name]
			profile.write()
		except Exception:
			log.error("Winamp Access: could not clean the configuration profile %s" % path, exc_info=True)


def _askAboutRemoval(bookmarks, settings):
	"""Runs on the GUI thread. Returns (remove the bookmarks, remove the settings)."""
	removeBookmarks = removeSettings = False
	question = wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION
	if bookmarks:
		removeBookmarks = _showMessage(
			"Do you want to remove your Winamp Access bookmarks?\n\n"
			"They are kept in the file %s in NVDA's user configuration folder. "
			"If you choose Yes, the file and all your bookmarks are deleted, and this cannot be reversed. "
			"If you choose No, the file is kept for the next time Winamp Access is installed." % BOOKMARK_FILE,
			question,
		) == wx.YES
	if settings:
		removeSettings = _showMessage(
			"Do you want to remove your saved Winamp Access settings?\n\n"
			"These are the choices made in the Winamp Access Settings dialog, and the jump and end of track review "
			"times set with Shift J and Control R. "
			"If you choose Yes, they are deleted from NVDA's configuration, including every configuration profile, "
			"and go back to their defaults if Winamp Access is installed again. "
			"If you choose No, they are kept.",
			question,
		) == wx.YES
	return removeBookmarks, removeSettings


def _askAndRemove():
	"""Runs on the GUI thread once NVDA's interface is up. Asks, and removes what the user agrees to remove."""
	try:
		bookmarks = bool(_bookmarkPaths())
		try:
			settings = _hasSettings()
		except Exception:
			log.debugWarning("Winamp Access: could not look for saved settings", exc_info=True)
			settings = False
		if not (bookmarks or settings):
			log.info("Winamp Access: no bookmarks or settings were found, so there is nothing to ask about")
			return
		removeBookmarks, removeSettings = _askAboutRemoval(bookmarks, settings)
		log.info("Winamp Access: removing bookmarks: %s, removing settings: %s" % (removeBookmarks, removeSettings))
		if removeBookmarks:
			_removeBookmarks()
		if removeSettings:
			_removeSettings()
	except Exception:
		# Nothing is deleted without an answer.
		log.error("Winamp Access: error while asking about removing bookmarks and settings", exc_info=True)


def _askWhenReady():
	"""Waits, in the background, for NVDA's interface to exist, then asks the questions on the GUI thread."""
	def wait():
		import sys
		for _ in range(INTERFACE_WAIT_SECONDS):
			time.sleep(1)
			# gui is not imported here, because it is being imported by NVDA about now.
			if getattr(sys.modules.get("gui"), "mainFrame", None) is not None:
				break
		else:
			log.error("Winamp Access: NVDA's interface did not appear, so bookmarks and settings are kept")
			return
		time.sleep(SETTLE_SECONDS)
		wx.CallAfter(_askAndRemove)

	threading.Thread(target=wait, name="WinampAccessRemoval", daemon=True).start()


def _isBeingUpdated():
	"""True if a new version of this add-on is waiting to be installed, which means this is an update and not a removal."""
	try:
		import globalVars
		folder = os.path.join(globalVars.appArgs.configPath, "addons")
		for name in os.listdir(folder):
			lowered = name.lower()
			if lowered.startswith(OWN_NAME.lower()) and lowered.endswith(".pendinginstall"):
				return True
	except Exception:
		log.debugWarning("Winamp Access: could not tell whether this is an update", exc_info=True)
	return False


def onUninstall():
	try:
		if _isBeingUpdated():
			log.info("Winamp Access: being updated, so bookmarks and settings are left alone")
			return
		log.info("Winamp Access: being removed. The questions about bookmarks and settings follow once NVDA has started")
		_askWhenReady()
	except Exception:
		# Whatever happens here must never get in the way of removing the add-on.
		log.error("Winamp Access: error while preparing to ask about removing bookmarks and settings", exc_info=True)

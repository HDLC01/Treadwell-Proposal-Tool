"""The Windows Call recorder (#847): records a call started from the BD CRM's Call button, turns both
sides into words on this PC, deletes the audio and sends the words to the CRM.

The logic (machine, payload, outbox, api, config, logs, startup) imports nothing Windows-only, so its
tests run anywhere. audio, transcribe, tray and app hold the Windows parts and load them lazily.
"""
__version__ = "1.0.0"
APP_NAME = "Treadwell Call Recorder"

# Atlas original activity bridge

The installed launcher uses app/bar/Atlas.exe and passes its explicit path to
coucou_bridge.py. The obsolete custom companion is retained only for recovery.
The bridge holds one activity mutex and launches the bar only for an explicit
--launch request. Its polling never restarts a bar after Quit. A later explicit
launch can reopen the bar while the existing activity bridge stays running.

Startup shortcut changes use backup-first transactions. Prior managed Atlas
Desktop.lnk names migrate to Atlas.lnk with recoverable bytes. Unrelated startup
applications, backup jobs and other existing integrations are preserved.

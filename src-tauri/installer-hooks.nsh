; Custom NSIS hooks for the NovelSummary installer (wired via
; bundle.windows.nsis.installerHooks in tauri.conf.json).
;
; WHY THIS EXISTS: the sidecar exe can be locked during an install by an
; ORPHANED sidecar process — the shell's hard-stop kill is TerminateProcess,
; and if the parent-PID watchdog in the sidecar fails to reap (or the app
; crashed), the sidecar keeps running with no parent. The stock Tauri template
; only kills the MAIN binary before installing, so the locked
; novel-summary-sidecar.exe aborts the install mid-way (observed 2026-11-22:
; new main exe written, old sidecar left behind, uninstall.exe + registry
; entry missing). Kill both image names up front; taskkill failing (nothing
; running) is fine and its code is intentionally ignored.

!macro NSIS_HOOK_PREINSTALL
  nsExec::Exec 'taskkill /F /IM novel-summary-sidecar.exe /T'
  Pop $0
  nsExec::Exec 'taskkill /F /IM novel-summary.exe /T'
  Pop $0
  ; Give Windows a beat to release the file handles before NSIS writes.
  Sleep 500
!macroend

; Installer hooks for the Windows (NSIS) installer: uninstalling removes the engines too.
;
; Engines, their models, the settings and the job history live in
; %LOCALAPPDATA%\data-optimizer-for-ai (platformdirs, `dataopt.core.settings`). Tauri's
; "Delete the application data" checkbox on the uninstall page removes only
; %APPDATA%\<identifier> and %LOCALAPPDATA%\<identifier> (logs, WebView data), and starts
; unticked. The hooks below remove the backend's folder too, and tick the box by default.
;
; The box starts ticked when the uninstaller gets /DELETEAPPDATA, so the app's uninstall entry
; carries that flag. Installing another version over this one runs the old uninstaller through
; the same entry, and there the data must stay: the installer takes the flag off the entry
; before its pages run and puts it back once it has installed.
;
; This file is included before the template's own defines and variables: functions here can
; use neither, so they spell the uninstall key out; macros expand later and can use both.

!define DATAOPT_DATA_DIR "data-optimizer-for-ai"
!define DATAOPT_UNINSTKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\Data Optimizer for AI"
!define DATAOPT_DELETE_FLAG " /DELETEAPPDATA"

; Runs once the installer's window exists, before the page that uninstalls an older version.
!define MUI_CUSTOMFUNCTION_GUIINIT DataoptKeepDataOnReinstall
Function DataoptKeepDataOnReinstall
  Push $0
  Push $1
  ReadRegStr $0 SHCTX "${DATAOPT_UNINSTKEY}" "UninstallString"
  ; StrLoc is declared by the template (StrFunc.nsh) for installer functions.
  ${StrLoc} $1 $0 "${DATAOPT_DELETE_FLAG}" ">"
  ${If} $1 != ""
    StrCpy $0 $0 $1 ; the command before the flag, which postinstall appended last
    WriteRegStr SHCTX "${DATAOPT_UNINSTKEY}" "UninstallString" $0
  ${EndIf}
  Pop $1
  Pop $0
FunctionEnd

!macro NSIS_HOOK_POSTINSTALL
  !if "${UNINSTKEY}" != "${DATAOPT_UNINSTKEY}"
    !error "hooks.nsh: DATAOPT_UNINSTKEY must match the product name in tauri.conf.json"
  !endif
  ; Uninstalling from Windows settings starts with "Delete the application data" ticked.
  WriteRegStr SHCTX "${UNINSTKEY}" "UninstallString" "$\"$INSTDIR\uninstall.exe$\"${DATAOPT_DELETE_FLAG}"
!macroend

!macro NSIS_HOOK_POSTUNINSTALL
  ; As the template does for its own folders: only when ticked, and never while updating.
  ${If} $DeleteAppDataCheckboxState = 1
  ${AndIf} $UpdateMode <> 1
    SetShellVarContext current
    DetailPrint "Deleting engines, models and settings: $LOCALAPPDATA\${DATAOPT_DATA_DIR}"
    RMDir /r "$LOCALAPPDATA\${DATAOPT_DATA_DIR}"
  ${EndIf}
!macroend

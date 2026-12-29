Unicode True
RequestExecutionLevel user
ManifestDPIAware true
SetCompressor /SOLID lzma
SetCompressorDictSize 8
!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "Sections.nsh"

!define PRODUCT "DJI Power Tray"
!define VERSION "1.0.0"
!define EXE "DJI-Power-Tray.exe"
!define UNKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\DjiPowerTray"
Name "${PRODUCT}"
OutFile "${OUTDIR}\DJI-Power-Tray-Setup.exe"
InstallDir "$LOCALAPPDATA\Programs\DJI Power Tray"
BrandingText "DJI Power Tray  ${VERSION}"
VIProductVersion "1.0.0.0"
VIAddVersionKey "ProductName" "${PRODUCT}"
VIAddVersionKey "CompanyName" "grablya95"
VIAddVersionKey "FileDescription" "Установка DJI Power Tray"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "grablya95"

!define MUI_COMPONENTSPAGE_NODESC
!define MUI_COMPONENTSPAGE_TEXT_TOP "Приложение будет доступно в меню «Пуск». Перед установкой закройте предыдущую версию через значок в трее."
!define MUI_COMPONENTSPAGE_TEXT_COMPLIST "Параметры установки"
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$INSTDIR\${EXE}"
!define MUI_FINISHPAGE_RUN_TEXT "Запустить DJI Power Tray"
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "Russian"

!macro CheckRunning
  check:
    System::Call 'kernel32::OpenEventW(i 0x100000, i 0, w "Local\DjiPowerTray.Show") p.r0'
    StrCmp $0 0 ready
    System::Call 'kernel32::CloseHandle(p r0)'
    MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "Закройте DJI Power Tray через меню значка в трее и нажмите «Повторить»." /SD IDCANCEL IDRETRY check
    Abort
  ready:
!macroend

Section "DJI Power Tray" App
  SectionIn RO
  SetShellVarContext current
  SetOutPath "$INSTDIR"
  File "${OUTDIR}\${EXE}"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  CreateShortcut "$SMPROGRAMS\DJI Power Tray.lnk" "$INSTDIR\${EXE}"
  WriteRegStr HKCU "${UNKEY}" "DisplayName" "${PRODUCT}"
  WriteRegStr HKCU "${UNKEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNKEY}" "DisplayIcon" "$INSTDIR\${EXE}"
  WriteRegStr HKCU "${UNKEY}" "Publisher" "grablya95"
  WriteRegStr HKCU "${UNKEY}" "URLInfoAbout" "https://github.com/grablya95/dji-power-tray"
  WriteRegStr HKCU "${UNKEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNKEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegDWORD HKCU "${UNKEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNKEY}" "NoRepair" 1
SectionEnd

Section /o "Создать ярлык на рабочем столе" Desktop
  CreateShortcut "$DESKTOP\DJI Power Tray.lnk" "$INSTDIR\${EXE}"
  WriteRegDWORD HKCU "${UNKEY}" "Desktop" 1
SectionEnd

Section /o "Запускать вместе с Windows" Startup
  CreateShortcut "$SMSTARTUP\DJI Power Tray.lnk" "$INSTDIR\${EXE}"
  WriteRegDWORD HKCU "${UNKEY}" "Startup" 1
SectionEnd

!macro CleanLink SectionId Key Folder
  ReadRegDWORD $0 HKCU "${UNKEY}" "${Key}"
  ${If} $0 == 1
  ${AndIfNot} ${SectionIsSelected} ${SectionId}
    Delete "${Folder}\DJI Power Tray.lnk"
    DeleteRegValue HKCU "${UNKEY}" "${Key}"
  ${EndIf}
!macroend

Section -Finish
  !insertmacro CleanLink "${Desktop}" "Desktop" "$DESKTOP"
  !insertmacro CleanLink "${Startup}" "Startup" "$SMSTARTUP"
SectionEnd

Function .onInit
  ReadRegDWORD $0 HKLM "SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full" "Release"
  ${If} $0 < 461808
    MessageBox MB_ICONSTOP|MB_OK "Для программы требуется .NET Framework 4.7.2 или новее. Обновите Windows и повторите установку." /SD IDOK
    Abort
  ${EndIf}
  StrCpy $INSTDIR "$LOCALAPPDATA\Programs\DJI Power Tray"
  !insertmacro CheckRunning
  ReadRegDWORD $0 HKCU "${UNKEY}" "Desktop"
  ${If} $0 == 1
    !insertmacro SelectSection ${Desktop}
  ${EndIf}
  ReadRegDWORD $0 HKCU "${UNKEY}" "Startup"
  ${If} $0 == 1
    !insertmacro SelectSection ${Startup}
  ${ElseIf} ${FileExists} "$SMSTARTUP\DJI Power Tray.lnk"
    SectionSetText ${Startup} "Заменить прежний автозапуск DJI Power Tray"
  ${EndIf}
FunctionEnd

Function un.onInit
  StrCpy $INSTDIR "$LOCALAPPDATA\Programs\DJI Power Tray"
  !insertmacro CheckRunning
FunctionEnd

Section "Uninstall"
  SetShellVarContext current
  Delete "$INSTDIR\${EXE}"
  Delete "$SMPROGRAMS\DJI Power Tray.lnk"
  ReadRegDWORD $0 HKCU "${UNKEY}" "Desktop"
  ${If} $0 == 1
    Delete "$DESKTOP\DJI Power Tray.lnk"
  ${EndIf}
  ReadRegDWORD $0 HKCU "${UNKEY}" "Startup"
  ${If} $0 == 1
    Delete "$SMSTARTUP\DJI Power Tray.lnk"
  ${EndIf}
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  DeleteRegKey HKCU "${UNKEY}"
SectionEnd

ForenAI Autopsy Bridge (Windows, current user only)

1. Install Autopsy from its official source. Close existing Autopsy windows.
2. Extract this installer ZIP. Inspect the scripts and verify the source with your instructor.
3. Run Install_ForenAI.cmd once and type YES. No administrator, Python or VS Code required.
   If Windows blocks downloaded PowerShell scripts, inspect them and use Properties > Unblock
   on the trusted ZIP before extracting it, or on the trusted individual PS1 files.
   Do not change organization-wide or system execution policy. Ask IT if group policy blocks it.
4. On the student website, download the named practice ZIP first. Do not rename it.
5. Click Autopsy automatic registration and launch. Allow the browser to open the external app.
   Confirm the local dialog. If the ZIP is not in Downloads, select it (or the extracted RAW).
   The bridge verifies SHA-256 before registration; it extracts only evidence.raw.
   The evidence and cases remain in %LOCALAPPDATA%\ForenAI\student_cases.
   Repeated requests for the same evidence can reopen the completed local case.
6. Use the web to submit answers. This bridge does not connect to the instructor's Autopsy or MCP.
7. Uninstall_ForenAI.cmd removes only the registered protocol; evidence is kept.

Browser and Windows policies may prevent external protocol launch. Use the existing manual
Autopsy ZIP or open the RAW manually if this happens. Autopsy CLI compatibility depends on version.

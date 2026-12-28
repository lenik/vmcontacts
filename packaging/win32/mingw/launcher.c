/* SPDX-License-Identifier: AGPL-3.0-or-later */
/* Starts vmcontacts.py from ..\share\vmcontacts with an installed Python. */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdio.h>
#include <wchar.h>

static int exists(const wchar_t *p) { return GetFileAttributesW(p) != INVALID_FILE_ATTRIBUTES; }

static const wchar_t *args_tail(void)
{
    const wchar_t *p = GetCommandLineW();
    if (*p == L'"') {
        p = wcschr(p + 1, L'"');
        p = p ? p + 1 : L"";
    } else {
        while (*p && *p != L' ' && *p != L'\t') p++;
    }
    while (*p == L' ' || *p == L'\t') p++;
    return p;
}

int WINAPI wWinMain(HINSTANCE inst, HINSTANCE prev, PWSTR cmd, int show)
{
    wchar_t dir[MAX_PATH], py[MAX_PATH], script[MAX_PATH * 2], line[32768];
    (void)inst; (void)prev; (void)cmd; (void)show;
    GetModuleFileNameW(NULL, dir, MAX_PATH);
    wchar_t *slash = wcsrchr(dir, L'\\');
    if (slash) *slash = 0;
    _snwprintf(script, MAX_PATH * 2, L"%ls\\..\\share\\vmcontacts\\vmcontacts.py", dir);

    const wchar_t *tail = args_tail();
    #ifdef VMC_CLI
    int cli = 1;
#else
    int cli = *tail != 0;
#endif
    const wchar_t *name = cli ? L"python.exe" : L"pythonw.exe";
    _snwprintf(py, MAX_PATH, L"%ls\\..\\python\\%ls", dir, name);
    if (!exists(py) && !SearchPathW(NULL, name, NULL, MAX_PATH, py, NULL)) {
        MessageBoxW(NULL, L"Python 3 with wxPython is required to run vmcontacts.", L"vmcontacts", MB_ICONERROR);
        return 1;
    }
    _snwprintf(line, 32768, L"\"%ls\" \"%ls\" %ls", py, script, tail);

    STARTUPINFOW si = { sizeof si };
    PROCESS_INFORMATION pi;
    if (!CreateProcessW(py, line, NULL, NULL, TRUE, 0, NULL, NULL, &si, &pi)) {
        MessageBoxW(NULL, L"Cannot start Python.", L"vmcontacts", MB_ICONERROR);
        return 1;
    }
    DWORD code = 0;
    WaitForSingleObject(pi.hProcess, INFINITE);
    GetExitCodeProcess(pi.hProcess, &code);
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    return (int)code;
}

#ifdef VMC_CLI
int wmain(void) { return wWinMain(GetModuleHandleW(NULL), NULL, NULL, 0); }
#endif

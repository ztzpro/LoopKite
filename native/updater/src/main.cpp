#include "update.hpp"
#include <algorithm>
#include <array>
#include <fstream>
#include <shellapi.h>

namespace lk
{
static void send(std::string line)
{
    line += '\n';
    DWORD sent = 0;
    require(WriteFile(GetStdHandle(STD_OUTPUT_HANDLE), line.data(), static_cast<DWORD>(line.size()), &sent, nullptr) &&
                sent == line.size(),
            "Host disconnected");
}
static fs::path image(HANDLE proc)
{
    std::array<wchar_t, 32768> buf{};
    DWORD n = static_cast<DWORD>(buf.size());
    require(QueryFullProcessImageNameW(proc, 0, buf.data(), &n), "Cannot identify host");
    return fs::canonical(fs::path(std::wstring(buf.data(), n)));
}
static std::string narrow(const wchar_t *arg)
{
    std::wstring s(arg);
    require(s.size() <= 64 && std::all_of(s.begin(), s.end(), [](auto c) { return c > 0 && c < 128; }),
            "Invalid arguments");
    return {s.begin(), s.end()};
}
static void displayVersion(const fs::path &root, const std::wstring &version)
{
    if (fs::exists(root / L"portable.flag"))
        return;
    constexpr auto key = L"Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\LoopKite_is1";
    wchar_t installed[1024]{};
    DWORD size = sizeof(installed);
    if (RegGetValueW(HKEY_CURRENT_USER, key, L"InstallLocation", RRF_RT_REG_SZ | RRF_SUBKEY_WOW6464KEY, nullptr,
                     installed, &size) != ERROR_SUCCESS)
        return;
    std::error_code ec;
    if (!fs::equivalent(root, installed, ec))
        return;
    HKEY h;
    if (RegOpenKeyExW(HKEY_CURRENT_USER, key, 0, KEY_SET_VALUE | KEY_WOW64_64KEY, &h) == ERROR_SUCCESS)
    {
        RegSetValueExW(h, L"DisplayVersion", 0, REG_SZ, reinterpret_cast<const BYTE *>(version.c_str()),
                       static_cast<DWORD>((version.size() + 1) * sizeof(wchar_t)));
        RegCloseKey(h);
    }
}
static void start(const fs::path &exe, const std::wstring &args, const fs::path &work, Handle &lease, bool probe)
{
    auto command = L"\"" + exe.wstring() + L"\"" + args;
    STARTUPINFOW si{sizeof(si)};
    PROCESS_INFORMATION pi{};
    if (probe)
    {
        std::ofstream flag(work / L"in-use");
        require(flag.good(), "Cannot record restart");
    }
    lease.reset();
    if (!CreateProcessW(exe.c_str(), command.data(), nullptr, nullptr, FALSE, CREATE_NEW_CONSOLE, nullptr,
                        exe.parent_path().c_str(), &si, &pi))
    {
        lease = acquire(exe.parent_path());
        if (probe)
            fs::remove(work / L"in-use");
        throw std::runtime_error("Restart failed");
    }
    auto child = handle(pi.hProcess);
    CloseHandle(pi.hThread);
    if (!probe)
        return;
    for (int i = 0; i < 450; ++i)
    {
        if (WaitForSingleObject(child.get(), 100) == WAIT_OBJECT_0)
        {
            lease = acquire(exe.parent_path());
            fs::remove(work / L"in-use");
            throw std::runtime_error("New host exited before ready");
        }
        if (fs::exists(work / L"ready"))
            return;
    }
    throw std::runtime_error("Readiness timeout; backup retained");
}
static int run(int argc, wchar_t **argv)
{
    require(argc == 7, "Expected host PID, version, size, SHA-256, port and demo flag");
    const auto pid = std::stoul(argv[1]);
    auto parent = handle(OpenProcess(SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid));
    auto exe = image(parent.get()), work = image(GetCurrentProcess()).parent_path(), root = exe.parent_path();
    auto id = work.filename().wstring();
    require(work.parent_path() == root && id.starts_with(L".loopkite-update-") && id.size() == 49 &&
                id.find_first_not_of(L"0123456789abcdef", 17) == std::wstring::npos,
            "Invalid update directory");
    bool web = exe.filename() == L"loopkite-web.exe";
    require((web || exe.filename() == L"loopkite.exe") && readSmall(root / L"runtime.lock") == "LoopKite",
            "Unexpected parent");
    auto version = narrow(argv[2]), hash = narrow(argv[4]);
    auto size = std::stoull(argv[3]);
    auto port = std::stoul(argv[5]);
    require(newer(version, readSmall(root / L"version.txt")) && hash.size() == 64 && port <= 65535, "Bad release");
    std::wstring args = web ? L" --no-browser --port " + std::to_wstring(port) : L"";
    if (narrow(argv[6]) == "1")
        args += L" --demo";
    try
    {
        auto bytes = download(version, size, [](int p) { send("PROGRESS " + std::to_string(p)); });
        require(sha256(bytes) == hash, "ZIP SHA-256 mismatch");
        extract(bytes, work / L"payload", version);
        send("PREPARED");
        char permit = 0;
        DWORD read = 0;
        require(ReadFile(GetStdHandle(STD_INPUT_HANDLE), &permit, 1, &read, nullptr) && read == 1 && permit == 'Y',
                "Not authorized");
        require(WaitForSingleObject(parent.get(), 60000) == WAIT_OBJECT_0, "Host still running");
        auto lease = acquire(root);
        require(newer(version, readSmall(root / L"version.txt")), "Target no longer newer");
        SetEnvironmentVariableW(L"PYINSTALLER_RESET_ENVIRONMENT", L"1");
        SetEnvironmentVariableW(L"LOOPKITE_UPDATE_READY", id.c_str());
        SetEnvironmentVariableW(L"LOOPKITE_UPDATE_VERSION", argv[2]);
        try
        {
            apply(root, work, [&] { start(exe, args, work, lease, true); });
        }
        catch (...)
        {
            if (fs::exists(work / L"rolled-back"))
            {
                SetEnvironmentVariableW(L"LOOPKITE_UPDATE_READY", nullptr);
                start(exe, args, work, lease, false);
            }
            throw;
        }
        displayVersion(root, argv[2]);
        std::ofstream(work / L"success") << "ok";
        return 0;
    }
    catch (const std::exception &e)
    {
        std::ofstream(work / L"failure.log") << e.what();
        throw;
    }
}
} // namespace lk

int WINAPI wWinMain(HINSTANCE, HINSTANCE, PWSTR, int)
{
    SetDllDirectoryW(L"");
    int argc = 0;
    auto argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    if (!argv)
        return 2;
    try
    {
        int code = lk::run(argc, argv);
        LocalFree(argv);
        return code;
    }
    catch (...)
    {
        LocalFree(argv);
        return 1;
    }
}

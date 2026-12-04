#include "update.hpp"
#include <fstream>

namespace lk
{
static void checkLocal(const fs::path &path)
{
    DWORD attr = GetFileAttributesW(path.c_str());
    if (attr == INVALID_FILE_ATTRIBUTES)
    {
        auto error = GetLastError();
        require(error == ERROR_FILE_NOT_FOUND || error == ERROR_PATH_NOT_FOUND, "Cannot inspect application directory");
    }
    else
        require(!(attr & FILE_ATTRIBUTE_REPARSE_POINT), "Unexpected junction or symbolic link");
}
Handle acquire(const fs::path &root)
{
    checkLocal(root);
    checkLocal(root / L"runtime.lock");
    return handle(CreateFileW((root / L"runtime.lock").c_str(), GENERIC_READ, 0, nullptr, OPEN_EXISTING,
                              FILE_ATTRIBUTE_NORMAL, nullptr));
}
void apply(const fs::path &root, const fs::path &work, const std::function<void()> &probe)
{
    require(work.parent_path() == root && work.filename().wstring().starts_with(L".loopkite-update-"),
            "Invalid transaction path");
    const auto payload = work / L"payload", backup = work / L"backup";
    for (auto path : {root, work, payload, payload / L"examples", root / L"examples"})
        checkLocal(path);
    for (const auto &item : Managed)
    {
        checkLocal(root / item);
        checkLocal(payload / item);
        require(item == L"_internal" ? fs::is_directory(payload / item) : fs::is_regular_file(payload / item),
                "Incomplete payload");
        if (fs::exists(root / item))
            require(item == L"_internal" ? fs::is_directory(root / item) : fs::is_regular_file(root / item),
                    "Unexpected target type");
    }
    require(fs::create_directory(backup), "Backup already exists");
    fs::create_directory(backup / L"examples");
    fs::create_directories(root / L"examples");
    // Renames on the same volume preserve the old tree, including obsolete runtime files.
    size_t entered = 0;
    try
    {
        for (const auto &item : Managed)
        {
            if (fs::exists(root / item))
                fs::rename(root / item, backup / item);
            ++entered;
            fs::rename(payload / item, root / item);
        }
        probe();
    }
    catch (...)
    {
        // Never roll back on top of a running, unacknowledged process.
        if (fs::exists(work / L"in-use"))
            throw;
        while (entered)
        {
            const auto &item = Managed[--entered];
            if (!fs::exists(payload / item))
                fs::rename(root / item, payload / item);
            if (fs::exists(backup / item))
                fs::rename(backup / item, root / item);
        }
        std::ofstream(work / L"rolled-back") << "restored";
        throw;
    }
}
} // namespace lk

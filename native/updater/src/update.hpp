#pragma once
#include <filesystem>
#include <functional>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>
#include <windows.h>

namespace lk
{
namespace fs = std::filesystem;
using Bytes = std::vector<unsigned char>;
using Handle = std::unique_ptr<void, decltype(&CloseHandle)>;
inline Handle handle(HANDLE value)
{
    if (!value || value == INVALID_HANDLE_VALUE)
        throw std::runtime_error("Windows handle unavailable");
    return Handle(value, CloseHandle);
}
inline void require(bool value, const char *reason)
{
    if (!value)
        throw std::runtime_error(reason);
}
inline constexpr size_t MaxZip = 256ULL * 1024 * 1024;
inline const std::vector<fs::path> Managed = {L"loopkite.exe", L"loopkite-web.exe",   L"_internal",
                                              L"README.md",    L"LICENSE-Python.txt", L"examples/public-notes.md",
                                              L"version.txt"};
std::string readSmall(const fs::path &file);
std::string sha256(const Bytes &data);
bool newer(const std::string &version, const std::string &previous);
Bytes download(const std::string &version, size_t size, const std::function<void(int)> &progress);
void extract(const Bytes &archive, const fs::path &destination, const std::string &version);
Handle acquire(const fs::path &root);
void apply(const fs::path &root, const fs::path &work, const std::function<void()> &probe);
} // namespace lk

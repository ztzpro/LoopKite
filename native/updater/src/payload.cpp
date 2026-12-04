#include "update.hpp"
#include <algorithm>
#include <array>
#include <cctype>
#include <charconv>
#include <fstream>
#include <miniz.h>
#include <set>

namespace lk
{
std::string readSmall(const fs::path &path)
{
    require(fs::file_size(path) <= 64, "Bad marker length");
    std::ifstream f(path, std::ios::binary);
    require(f.good(), "Unreadable marker");
    return {std::istreambuf_iterator<char>(f), {}};
}
static std::array<int, 3> numbers(std::string_view text)
{
    std::array<int, 3> components{};
    for (int i = 0; i < 3; ++i)
    {
        auto part = text.substr(0, text.find('.'));
        require(!part.empty() && part.size() <= 5 && (part.size() == 1 || part.front() != '0') && part.front() >= '0',
                "Bad version");
        auto [ptr, ec] = std::from_chars(part.data(), part.data() + part.size(), components[i]);
        require(ec == std::errc{} && ptr == part.data() + part.size() && components[i] <= 65535, "Bad version");
        require(i < 2 ? part.size() < text.size() : part.size() == text.size(), "Bad version");
        if (i < 2)
            text.remove_prefix(part.size() + 1);
    }
    return components;
}
bool newer(const std::string &v, const std::string &prev)
{
    return numbers(v) > numbers(prev);
}

static fs::path safeName(std::string raw)
{
    require(raw.starts_with("LoopKite/") && raw.size() <= 230, "Invalid ZIP root");
    raw.erase(0, 9);
    if (raw.empty())
        return {};
    if (raw.back() == '/')
        raw.pop_back();
    require(!raw.empty() && raw.back() != '/', "Invalid directory name");
    // The onedir build has ASCII-only member names. The target directory itself may be Unicode.
    for (unsigned char ch : raw)
        require(ch >= 32 && ch < 127 && !strchr("\\:*?\"<>|", ch), "Unsafe ZIP name");
    for (size_t pos = 0; pos < raw.size();)
    {
        const auto end = raw.find('/', pos);
        auto part = raw.substr(pos, end - pos);
        require(!part.empty() && part.back() != '.' && part.back() != ' ', "Unsafe ZIP segment");
        part = part.substr(0, part.find('.'));
        for (auto &c : part)
            c = static_cast<char>(toupper(c));
        require(part != "CON" && part != "NUL" && part != "PRN" && part != "AUX" && part != "CONIN$" &&
                    part != "CONOUT$" &&
                    !(part.size() == 4 && (part.starts_with("COM") || part.starts_with("LPT")) && isdigit(part.back())),
                "Reserved ZIP name");
        if (end == std::string::npos)
            break;
        pos = end + 1;
    }
    const fs::path path(raw);
    require(raw == "examples" || raw == "portable.flag" || raw == "runtime.lock" || raw.starts_with("_internal/") ||
                std::find(Managed.begin(), Managed.end(), path) != Managed.end(),
            "Unexpected ZIP member");
    return path;
}
void extract(const Bytes &archive, const fs::path &dest, const std::string &version)
{
    require(archive.size() <= MaxZip && fs::create_directory(dest), "Invalid staging directory");
    mz_zip_archive zip{};
    require(mz_zip_reader_init_mem(&zip, archive.data(), archive.size(), 0), "Invalid ZIP");
    struct End
    {
        mz_zip_archive *zip;
        ~End()
        {
            mz_zip_reader_end(zip);
        }
    } end{&zip};
    std::set<std::string> names;
    uint64_t total = 0;
    const auto count = mz_zip_reader_get_num_files(&zip);
    require(count <= 20000, "Too many ZIP entries");
    for (mz_uint i = 0; i < count; ++i)
    {
        mz_zip_archive_file_stat item{};
        require(mz_zip_reader_file_stat(&zip, i, &item) && !item.m_is_encrypted &&
                    ((item.m_external_attr >> 16) & 0170000) != 0120000 &&
                    !(item.m_external_attr & FILE_ATTRIBUTE_REPARSE_POINT),
                "Invalid ZIP entry");
        const auto length = mz_zip_reader_get_filename(&zip, i, nullptr, 0);
        require(length == strlen(item.m_filename) + 1, "Ambiguous ZIP entry");
        auto path = safeName(item.m_filename);
        if (item.m_is_directory)
            continue;
        auto key = path.generic_string();
        for (auto &c : key)
            c = static_cast<char>(tolower(c));
        require(!key.empty() && names.insert(key).second, "Duplicate ZIP member");
        require(item.m_uncomp_size <= 128ULL * 1024 * 1024 && (total += item.m_uncomp_size) <= 1024ULL * 1024 * 1024,
                "ZIP expansion limit");
        auto out = dest / path;
        fs::create_directories(out.parent_path());
        Bytes buffer(static_cast<size_t>(item.m_uncomp_size) + 1);
        require(mz_zip_reader_extract_to_mem(&zip, i, buffer.data(), buffer.size(), 0), "ZIP CRC or extraction failed");
        auto file =
            handle(CreateFileW(out.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr));
        DWORD written = 0;
        require(WriteFile(file.get(), buffer.data(), static_cast<DWORD>(item.m_uncomp_size), &written, nullptr) &&
                    written == item.m_uncomp_size,
                "Cannot write ZIP entry");
    }
    for (auto &file : Managed)
        require(file == L"_internal" ? fs::is_directory(dest / file) : fs::is_regular_file(dest / file),
                "Incomplete update");
    require(readSmall(dest / L"version.txt") == version && readSmall(dest / L"runtime.lock") == "LoopKite" &&
                readSmall(dest / L"portable.flag") == "portable" &&
                fs::is_regular_file(dest / L"_internal/loopkite_web/static/index.html"),
            "Wrong release payload");
}
} // namespace lk

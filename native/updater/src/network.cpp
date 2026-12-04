#include "update.hpp"
#include <array>
#include <bcrypt.h>
#include <winhttp.h>

namespace lk
{
std::string sha256(const Bytes &data)
{
    std::array<unsigned char, 32> digest{};
    require(BCryptHash(BCRYPT_SHA256_ALG_HANDLE, nullptr, 0, const_cast<PUCHAR>(data.data()),
                       static_cast<ULONG>(data.size()), digest.data(), 32) >= 0,
            "Cannot calculate SHA-256");
    constexpr char hex[] = "0123456789abcdef";
    std::string result;
    for (auto value : digest)
    {
        result += hex[value >> 4];
        result += hex[value & 15];
    }
    return result;
}
using Internet = std::unique_ptr<void, decltype(&WinHttpCloseHandle)>;
static Internet checked(HINTERNET h)
{
    require(h != nullptr, "WinHTTP error");
    return Internet(h, WinHttpCloseHandle);
}
Bytes download(const std::string &version, size_t size, const std::function<void(int)> &progress)
{
    require(size && size <= MaxZip && newer(version, "0.0.0"), "Invalid update metadata");
    std::wstring v(version.begin(), version.end());
    std::wstring url =
        L"https://github.com/ztzpro/LoopKite/releases/download/v" + v + L"/LoopKite-v" + v + L"-Portable-x64.zip";
    auto session =
        checked(WinHttpOpen(L"LoopKite-Updater/1", WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY, nullptr, nullptr, 0));
    require(WinHttpSetTimeouts(session.get(), 10000, 10000, 15000, 30000), "Cannot set network timeout");
    for (int redirects = 0; redirects <= 4; ++redirects)
    {
        URL_COMPONENTS parts{};
        parts.dwStructSize = sizeof(parts);
        parts.dwHostNameLength = parts.dwUrlPathLength = parts.dwUserNameLength = parts.dwPasswordLength = DWORD(-1);
        require(WinHttpCrackUrl(url.c_str(), 0, 0, &parts) && parts.nScheme == INTERNET_SCHEME_HTTPS &&
                    parts.nPort == 443 && !parts.dwUserNameLength && !parts.dwPasswordLength,
                "Unsafe redirect");
        const std::wstring host(parts.lpszHostName, parts.dwHostNameLength);
        require(host == L"github.com" || host == L"release-assets.githubusercontent.com" ||
                    host == L"objects.githubusercontent.com",
                "Unexpected download host");
        auto connection = checked(WinHttpConnect(session.get(), host.c_str(), 443, 0));
        auto request = checked(WinHttpOpenRequest(connection.get(), L"GET", parts.lpszUrlPath, nullptr, nullptr,
                                                  nullptr, WINHTTP_FLAG_SECURE | WINHTTP_FLAG_ESCAPE_DISABLE));
        DWORD policy = WINHTTP_OPTION_REDIRECT_POLICY_NEVER;
        require(WinHttpSetOption(request.get(), WINHTTP_OPTION_REDIRECT_POLICY, &policy, sizeof(policy)),
                "Redirect policy failed");
        require(WinHttpSendRequest(request.get(), nullptr, 0, nullptr, 0, 0, 0) &&
                    WinHttpReceiveResponse(request.get(), nullptr),
                "Download failed");
        DWORD status = 0, len = sizeof(status);
        require(WinHttpQueryHeaders(request.get(), WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER, nullptr,
                                    &status, &len, nullptr),
                "Missing HTTP status");
        if (status == 301 || status == 302 || status == 307 || status == 308)
        {
            std::array<wchar_t, 16384> location{};
            len = sizeof(location);
            require(WinHttpQueryHeaders(request.get(), WINHTTP_QUERY_LOCATION, nullptr, location.data(), &len, nullptr),
                    "Bad redirect");
            url.assign(location.data(), len / sizeof(wchar_t));
            continue;
        }
        require(status == 200, "Release asset unavailable");
        Bytes data(size);
        size_t offset = 0;
        int last = -1;
        while (offset < size)
        {
            DWORD read = 0;
            require(WinHttpReadData(request.get(), data.data() + offset,
                                    static_cast<DWORD>(std::min(size - offset, size_t(65536))), &read) &&
                        read,
                    "Incomplete ZIP");
            offset += read;
            int percent = static_cast<int>(100 * offset / size);
            if (percent != last)
            {
                progress(percent);
                last = percent;
            }
        }
        unsigned char extra;
        DWORD read = 0;
        require(WinHttpReadData(request.get(), &extra, 1, &read) && read == 0, "Unexpected ZIP length");
        return data;
    }
    throw std::runtime_error("Too many redirects");
}
} // namespace lk

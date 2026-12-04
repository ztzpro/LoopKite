#include "update.hpp"
#include <fstream>
#include <iostream>
#include <miniz.h>
using namespace lk;

static void rejects(const std::function<void()> &action)
{
    try
    {
        action();
    }
    catch (const std::exception &)
    {
        return;
    }
    throw std::runtime_error("expected rejection");
}
static Bytes makeZip(std::string extra)
{
    mz_zip_archive zip{};
    require(mz_zip_writer_init_heap(&zip, 0, 0), "init");
    auto put = [&](std::string name, std::string content) {
        require(mz_zip_writer_add_mem(&zip, ("LoopKite/" + name).c_str(), content.data(), content.size(), 0), "write");
    };
    for (auto item : Managed)
        if (item != L"_internal")
            put(item.generic_string(), item == L"version.txt" ? "1.1.0" : "new");
    put("_internal/loopkite_web/static/index.html", "new");
    put("runtime.lock", "LoopKite");
    put("portable.flag", "portable");
    if (!extra.empty())
        put(extra, "bad");
    void *memory = nullptr;
    size_t length = 0;
    require(mz_zip_writer_finalize_heap_archive(&zip, &memory, &length), "finish");
    Bytes result((unsigned char *)memory, (unsigned char *)memory + length);
    mz_free(memory);
    mz_zip_writer_end(&zip);
    return result;
}
int wmain(int argc, wchar_t **argv)
{
    const auto root = fs::current_path() /
                      ("fixture-" + std::to_string(GetCurrentProcessId()) + "-" + std::to_string(GetTickCount64()));
    try
    {
        require(fs::create_directory(root), "new test root");
        if (argc == 3)
        {
            std::ifstream f(fs::path(argv[1]), std::ios::binary);
            require(f.good(), "read distribution");
            Bytes data(std::istreambuf_iterator<char>(f), {});
            const std::wstring v(argv[2]);
            extract(data, root / L"distribution", std::string(v.begin(), v.end()));
            std::cout << "real portable ZIP extracted and validated\n";
        }
        require(newer("1.10.0", "1.9.3") && !newer("1.0.1", "1.0.1"), "versions");
        rejects([] { newer("../tag", "1.0.0"); });
        require(sha256({'a', 'b', 'c'}) == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
                "SHA256");
        int n = 0;
        for (auto member : {"_internal/../bad", "_internal/sub:stream", "Data/secret", "_internal/CON.txt",
                            "_internal/Loopkite_web/static/index.html"})
        {
            auto stage = root / ("bad-" + std::to_string(n++));
            auto archive = makeZip(member);
            rejects([&] { extract(archive, stage, "1.1.0"); });
        }
        fs::create_directories(root / L"Data");
        std::ofstream(root / L"Data/tools.json") << "user";
        std::ofstream(root / L"runtime.lock") << "LoopKite";
        {
            auto lease = acquire(root);
            rejects([&] { acquire(root); });
        }
        std::ofstream(root / L"loopkite.exe") << "old";
        fs::create_directories(root / L"_internal");
        std::ofstream(root / L"_internal/old.dll") << "old";
        auto work = root / L".loopkite-update-rollback";
        fs::create_directory(work);
        extract(makeZip(""), work / L"payload", "1.1.0");
        rejects([&] { apply(root, work, [] { throw std::runtime_error("boot failed"); }); });
        require(readSmall(root / L"loopkite.exe") == "old" && fs::exists(root / L"_internal/old.dll") &&
                    !fs::exists(root / L"version.txt"),
                "rollback");
        work = root / L".loopkite-update-success";
        fs::create_directory(work);
        extract(makeZip(""), work / L"payload", "1.1.0");
        apply(root, work, [] {});
        require(readSmall(root / L"version.txt") == "1.1.0" && !fs::exists(root / L"_internal/old.dll") &&
                    !fs::exists(root / L"portable.flag") && readSmall(root / L"Data/tools.json") == "user",
                "commit");
        fs::remove_all(root);
        std::cout << "validated version, SHA-256, ZIP, concurrency, rollback and commit\n";
        return 0;
    }
    catch (const std::exception &e)
    {
        std::cerr << e.what() << "\n";
        return 1;
    }
}

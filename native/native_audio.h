#pragma once

#include <filesystem>

class abort_callback;

namespace sonic {

void serve_native_decode(const std::filesystem::path& directory, abort_callback& abort);

}

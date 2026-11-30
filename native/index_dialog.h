#pragma once

#include "search.h"

namespace sonic {

using LoadIndexStatus = std::function<std::optional<IndexStatus>(HWND)>;
using RetryIndex = std::function<std::optional<RetrySummary>(HWND)>;

void show_index_status(const std::filesystem::path& database, const LoadIndexStatus& load, const RetryIndex& retry);

}

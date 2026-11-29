#pragma once

#include "search.h"

namespace sonic {

struct JourneyEntry {
    JourneyStop stop;
    std::string title;
};

bool edit_journey(std::vector<JourneyEntry>& entries, DurationRange& durations);

}

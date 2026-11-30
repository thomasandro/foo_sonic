#pragma once

#include "search.h"

namespace sonic {

struct JourneyEntry {
    JourneyStop stop;
    std::string title;
};

using PreviewJourney = std::function<bool(HWND, const JourneyOptions&, metadb_handle_list&)>;

bool edit_journey(std::vector<JourneyEntry>& entries, JourneyOptions& settings,
                  metadb_handle_list& preview_tracks, const PreviewJourney& preview);

}

const BENGALURU_HUBS = [
  { keywords: ["koramangala", "depot"], lat: 12.9352, lng: 77.6245 },
  { keywords: ["indiranagar"], lat: 12.9784, lng: 77.6408 },
  { keywords: ["whitefield", "itpl"], lat: 12.9698, lng: 77.75 },
  { keywords: ["hsr"], lat: 12.9121, lng: 77.6446 },
  { keywords: ["electronic city", "ecity"], lat: 12.8452, lng: 77.6602 },
  { keywords: ["peenya"], lat: 13.0285, lng: 77.5197 },
  { keywords: ["yeshwanthpur"], lat: 13.025, lng: 77.534 },
  { keywords: ["hebbal"], lat: 13.0358, lng: 77.597 },
  { keywords: ["yelahanka"], lat: 13.1007, lng: 77.5963 },
  { keywords: ["jayanagar"], lat: 12.9299, lng: 77.5838 },
  { keywords: ["mg road"], lat: 12.9756, lng: 77.6066 },
  { keywords: ["bellandur"], lat: 12.9279, lng: 77.6762 },
  { keywords: ["marathahalli"], lat: 12.9591, lng: 77.6974 },
  { keywords: ["bommasandra"], lat: 12.8165, lng: 77.6933 },
  { keywords: ["banashankari"], lat: 12.9255, lng: 77.5468 },
  { keywords: ["domlur"], lat: 12.9609, lng: 77.6387 },
];

export function resolveHubCoords(address, fallbackLat, fallbackLng) {
  const lower = (address || "").toLowerCase();
  for (const hub of BENGALURU_HUBS) {
    if (hub.keywords.some((kw) => lower.includes(kw))) {
      return { lat: hub.lat, lng: hub.lng };
    }
  }
  return { lat: fallbackLat, lng: fallbackLng };
}

export function estimateLegMetrics(lat1, lng1, lat2, lng2) {
  const R = 6371.0;
  const toRad = (deg) => (deg * Math.PI) / 180.0;
  const dLat = toRad(lat2 - lat1);
  const dLng = toRad(lng2 - lng1);
  const a =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.sin(dLng / 2) ** 2;
  const crowKm = 2 * R * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
  const roadKm = Math.max(2.0, Number((crowKm * 1.32).toFixed(2)));
  const estDurationMin = Math.max(10, Math.round((roadKm / 24.0) * 60));
  const elevationGainM = Math.round(Math.abs(lat2 - lat1) * 420 + Math.abs(lng2 - lng1) * 260);
  return { distance_km: roadKm, est_duration_min: estDurationMin, elevation_gain_m: elevationGainM };
}

/**
 * Parse highlighted text from ERPs, Google Sheets, emails, or courier portals.
 */
export function parseCapturedOrderText(rawText) {
  const text = (rawText || "").trim();
  if (!text) return {};

  const out = {};

  // Order code e.g. ORD-901, DEL-104, EXT-202
  const codeMatch = text.match(/\b((?:ORD|DEL|EXT|AWB)-[A-Z0-9-]+)\b/i);
  if (codeMatch) {
    out.orderCode = codeMatch[1].toUpperCase();
  }

  // Payload kg e.g. "420 kg" or "weight: 500kg"
  const kgMatch = text.match(/(\d+(?:\.\d+)?)\s*kg\b/i);
  if (kgMatch) {
    out.payloadKg = Math.round(Number(kgMatch[1]));
  }

  // Deadline mins or hours
  const minMatch = text.match(/(\d+)\s*(?:min|mins|minutes)\b/i);
  const hrMatch = text.match(/(\d+(?:\.\d+)?)\s*(?:hr|hrs|hour|hours|h)\b/i);
  if (minMatch) {
    out.deadlineMins = Math.max(15, Number(minMatch[1]));
  } else if (hrMatch) {
    out.deadlineMins = Math.max(15, Math.round(Number(hrMatch[1]) * 60));
  }

  // Priority
  if (/\b(urgent|asap|express|critical|high)\b/i.test(text)) {
    out.priority = "URGENT";
  } else if (/\blow\b/i.test(text)) {
    out.priority = "LOW";
  } else {
    out.priority = "NORMAL";
  }

  // Explicit Pickup: ... / Drop: ... lines
  const pickupLine = text.match(/pickup\s*[:\-]\s*([^\n|;,]+)/i);
  const dropLine = text.match(/(?:drop|dest|destination|deliver(?:y)?\s*to)\s*[:\-]\s*([^\n|;,]+)/i);
  if (pickupLine) out.pickup = pickupLine[1].trim();
  if (dropLine) out.drop = dropLine[1].trim();

  // "A to B" or "A -> B" pattern
  if (!out.pickup || !out.drop) {
    const arrowMatch = text.match(
      /([A-Za-z0-9\s.,-]{3,40}?)\s*(?:->|→|\bto\b)\s*([A-Za-z0-9\s.,-]{3,40}?)(?=\s*(?:\||;|,|\n|\d+\s*kg|$))/i
    );
    if (arrowMatch) {
      if (!out.pickup) out.pickup = arrowMatch[1].replace(/^(?:ORD|DEL|EXT)-[A-Z0-9-]+\s*[:|]?\s*/i, "").trim();
      if (!out.drop) out.drop = arrowMatch[2].trim();
    }
  }

  // Tab- or pipe-delimited spreadsheet columns fallback: [Code?, Pickup, Drop, ...]
  if ((!out.pickup || !out.drop) && (text.includes("\t") || text.includes("|"))) {
    const sep = text.includes("\t") ? "\t" : "|";
    const cols = text
      .split(sep)
      .map((c) => c.trim())
      .filter((c) => c && !/^(?:ORD|DEL|EXT)-[A-Z0-9-]+$/i.test(c) && !/^\d+(\.\d+)?\s*kg$/i.test(c));
    if (cols.length >= 2) {
      if (!out.pickup) out.pickup = cols[0];
      if (!out.drop) out.drop = cols[1];
    }
  }

  return out;
}

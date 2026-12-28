import manifestCsv from "./merchantTiles/manifest.csv?raw";

const GENERIC_PREFIX = "GENERIC:";

function normalizeMerchant(value) {
  return String(value ?? "")
    .trim()
    .replace(/\s+/g, " ")
    .toUpperCase();
}

function normalizeCategoryKey(value) {
  return String(value ?? "")
    .trim()
    .replace(/\s+/g, " ")
    .toLowerCase();
}

function parseManifest(text) {
  const lines = text
    .replace(/^\uFEFF/, "")
    .split(/\r?\n/)
    .filter((line) => line.trim());
  const header = lines[0].split(",");
  const index = new Map(header.map((name, position) => [name, position]));
  return lines.slice(1).map((line) => {
    const cells = line.split(",");
    const cell = (name) => cells[index.get(name)] ?? "";
    return {
      slug: cell("slug"),
      merchant: cell("merchant"),
      aliases: cell("aliases")
        .split("|")
        .map((alias) => alias.trim())
        .filter(Boolean),
      tile32: cell("tile_32"),
      tile64: cell("tile_64"),
      tileKind: cell("tile_kind"),
    };
  });
}

function publicTilePath(tilePath) {
  if (!tilePath.startsWith("tiles/")) {
    throw new Error(`Merchant tile path is outside the bundled pack: ${tilePath}`);
  }
  return `/${tilePath.replace(/^tiles\//, "merchant-tiles/")}`;
}

const rows = parseManifest(manifestCsv);
const merchantRows = rows.filter((row) => row.tileKind !== "generic");
const genericRows = rows.filter((row) => row.tileKind === "generic");
const genericBySlug = new Map(genericRows.map((row) => [row.slug, row]));
const genericAliasToSlug = new Map();

for (const row of genericRows) {
  for (const alias of row.aliases) {
    const key = normalizeCategoryKey(alias);
    if (key && !genericAliasToSlug.has(key)) {
      genericAliasToSlug.set(key, row.slug);
    }
  }
}

export function categoryTileSlug(category) {
  const key = normalizeCategoryKey(category);
  if (!key) {
    return "other";
  }
  const hyphenated = key.replace(/[/_]+/g, "-").replace(/\s+/g, "-").replace(/-+/g, "-");
  if (genericBySlug.has(hyphenated)) {
    return hyphenated;
  }
  return genericAliasToSlug.get(key) ?? "other";
}

function tileAlt(row) {
  if (row.tileKind !== "generic") {
    return row.merchant;
  }
  if (row.merchant.startsWith(GENERIC_PREFIX)) {
    return row.merchant.slice(GENERIC_PREFIX.length).trim();
  }
  return row.merchant;
}

function toTile(row, matchedAlias) {
  const src = publicTilePath(row.tile32);
  const sharp = publicTilePath(row.tile64);
  return {
    kind: row.tileKind === "generic" ? "generic" : "merchant",
    slug: row.slug,
    matchedAlias,
    src,
    srcSet: `${src} 32w, ${sharp} 64w`,
    alt: tileAlt(row),
  };
}

function bestMerchant(haystack) {
  let best = null;
  for (const row of merchantRows) {
    for (const alias of row.aliases) {
      const needle = normalizeMerchant(alias);
      if (!needle) {
        continue;
      }
      const at = haystack.indexOf(needle);
      if (at < 0) {
        continue;
      }
      if (
        best === null ||
        needle.length > best.needle.length ||
        (needle.length === best.needle.length && at < best.at)
      ) {
        best = { row, needle, alias, at };
      }
    }
  }
  return best;
}

export function matchMerchantTile(payee, category) {
  const haystack = normalizeMerchant(payee);
  if (haystack) {
    const match = bestMerchant(haystack);
    if (match) {
      return toTile(match.row, match.alias);
    }
  }
  const slug = categoryTileSlug(category);
  const row = genericBySlug.get(slug) ?? genericBySlug.get("other");
  if (!row) {
    throw new Error("Merchant tile pack is missing the other category tile");
  }
  return toTile(row, null);
}

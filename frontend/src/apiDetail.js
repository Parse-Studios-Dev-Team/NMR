const PYDANTIC_PREFIX = /^value error,\s*/i;

function detailText(detail) {
  if (typeof detail === "string") {
    return detail.trim();
  }
  if (Array.isArray(detail)) {
    return detail
      .map((item) => {
        if (typeof item === "string") {
          return item.trim();
        }
        if (item && typeof item.msg === "string") {
          return item.msg.trim();
        }
        return "";
      })
      .filter(Boolean)
      .join(" ");
  }
  if (detail && typeof detail === "object" && typeof detail.msg === "string") {
    return detail.msg.trim();
  }
  return "";
}

export function plainApiDetail(detail, fallback) {
  const text = detailText(detail).replace(PYDANTIC_PREFIX, "");
  if (!text) {
    return fallback;
  }
  if (/valid decimal/i.test(text)) {
    return "Enter an amount like 12.34.";
  }
  return text;
}

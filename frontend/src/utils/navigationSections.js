export const COLLAPSED_NAV_STORAGE_KEY = "molidock-collapsed-nav-sections";

export function readCollapsedNavSections(storage, allowedSections) {
  try {
    const raw = storage?.getItem(COLLAPSED_NAV_STORAGE_KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    if (!Array.isArray(parsed)) return [];
    const allowed = new Set(allowedSections);
    return [...new Set(parsed.filter((section) => typeof section === "string" && allowed.has(section)))];
  } catch {
    return [];
  }
}

export function toggleCollapsedNavSection(collapsed, section) {
  return collapsed.includes(section)
    ? collapsed.filter((item) => item !== section)
    : [...collapsed, section];
}

export function writeCollapsedNavSections(storage, collapsed) {
  try {
    storage?.setItem(COLLAPSED_NAV_STORAGE_KEY, JSON.stringify(collapsed));
    return true;
  } catch {
    return false;
  }
}

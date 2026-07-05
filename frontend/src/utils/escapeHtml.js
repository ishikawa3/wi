/**
 * Escape a value for safe interpolation into an HTML string (e.g. Leaflet
 * popup content built via template literals and passed to bindPopup, which
 * inserts it via innerHTML without any escaping of its own).
 */
export function escapeHtml(value) {
  if (value === null || value === undefined) return '';
  return String(value)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

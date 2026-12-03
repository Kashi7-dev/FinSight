export function externalSourceUrl(source: string | null | undefined): string | null {
  if (!source) return null;
  try {
    const url = new URL(source);
    return (url.protocol === "https:" || url.protocol === "http:") && !url.username && !url.password
      ? url.href : null;
  } catch {
    return null;
  }
}

export function pdfSourceAddress(objectUrl: string, page?: number | null): string {
  return typeof page === "number" && Number.isInteger(page) && page > 0 ? objectUrl + "#page=" + page : objectUrl;
}

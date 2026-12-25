/** A sector name as the catalogs spell it: `Financial Services` to `financial_services`. */
export function sectorKey(name: string): string {
  return name.toLowerCase().replaceAll(" ", "_");
}

export function parseLineLimit(raw: string): number {
  const digits = raw.replace(/\D+/g, "");
  const value = Number.parseInt(digits, 10);
  return Number.isFinite(value) ? Math.max(0, value) : 0;
}

export function digitsOnlyField(input: HTMLInputElement): void {
  input.addEventListener("input", () => {
    const filtered = input.value.replace(/\D+/g, "");
    if (input.value !== filtered) {
      input.value = filtered;
    }
  });
}

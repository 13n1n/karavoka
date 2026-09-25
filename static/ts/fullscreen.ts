export function setupPseudoFullscreen(button: HTMLElement, wrap: HTMLElement): void {
  const toggle = () => wrap.classList.toggle("pseudo-full");
  button.addEventListener("click", toggle);
  const onKey = (event: KeyboardEvent) => {
    if (event.key === "Escape" && wrap.classList.contains("pseudo-full")) {
      wrap.classList.remove("pseudo-full");
    }
  };
  window.addEventListener("keydown", onKey);
}

export function isPseudoFullscreen(wrap: HTMLElement): boolean {
  return wrap.classList.contains("pseudo-full");
}

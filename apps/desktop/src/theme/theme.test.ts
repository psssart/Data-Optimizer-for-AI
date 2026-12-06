import { describe, expect, it } from "vitest";

import { applyTheme, resolveTheme } from "./theme";

describe("resolveTheme", () => {
  it("follows the system when asked", () => {
    expect(resolveTheme("system", "light")).toBe("light");
    expect(resolveTheme("system", "dark")).toBe("dark");
  });

  it("is dark when the system reports no theme", () => {
    expect(resolveTheme("system", null)).toBe("dark");
  });

  it("keeps an explicit choice", () => {
    expect(resolveTheme("light", "dark")).toBe("light");
    expect(resolveTheme("dark", "light")).toBe("dark");
  });
});

describe("applyTheme", () => {
  it("toggles the dark class", () => {
    const root = { classList: new Set<string>(), style: {} as { colorScheme?: string } };
    const element = {
      classList: {
        toggle: (name: string, on: boolean) =>
          on ? root.classList.add(name) : root.classList.delete(name),
      },
      style: root.style,
    } as unknown as HTMLElement;
    applyTheme("dark", element);
    expect(root.classList.has("dark")).toBe(true);
    expect(root.style.colorScheme).toBe("dark");
    applyTheme("light", element);
    expect(root.classList.has("dark")).toBe(false);
  });
});

import { describe, expect, it } from "vitest";
import { isIosBrowserTab, urlBase64ToUint8Array } from "./push";

describe("urlBase64ToUint8Array", () => {
  it("decodes base64url without padding", () => {
    // "hi?" in base64 is "aGk/" -> base64url "aGk_"
    expect(Array.from(urlBase64ToUint8Array("aGk_"))).toEqual([104, 105, 63]);
    expect(Array.from(urlBase64ToUint8Array("AQ"))).toEqual([1]);
  });

  it("gives 65 bytes for a VAPID public key", () => {
    const key = "B" + "A".repeat(86); // 87 base64url characters, like generate-vapid prints
    expect(urlBase64ToUint8Array(key).length).toBe(65);
  });
});

describe("isIosBrowserTab", () => {
  const iphone = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15";
  it("is true in Safari, false once installed or on other devices", () => {
    expect(isIosBrowserTab(iphone, false)).toBe(true);
    expect(isIosBrowserTab(iphone, true)).toBe(false);
    expect(isIosBrowserTab("Mozilla/5.0 (X11; Linux x86_64) Chrome/140", false)).toBe(false);
  });
});

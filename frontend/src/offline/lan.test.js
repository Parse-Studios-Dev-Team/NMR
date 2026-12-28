import { homeNetworkDisplay, isPrivateIPv4, lanOriginFromLocation, uiLanUrl } from "./lan.js";

test("private IPv4 ranges count as LAN and loopback does not", () => {
  expect(isPrivateIPv4("192.168.0.8")).toBe(true);
  expect(isPrivateIPv4("10.0.0.8")).toBe(true);
  expect(isPrivateIPv4("172.16.4.2")).toBe(true);
  expect(isPrivateIPv4("172.17.0.2")).toBe(false);
  expect(isPrivateIPv4("172.30.0.2")).toBe(false);
  expect(isPrivateIPv4("172.31.255.255")).toBe(false);
  expect(isPrivateIPv4("127.0.0.1")).toBe(false);
  expect(isPrivateIPv4("localhost")).toBe(false);
  expect(isPrivateIPv4("8.8.8.8")).toBe(false);
});

test("wifi clients keep the page origin when it is already a LAN URL", () => {
  expect(
    lanOriginFromLocation(
      { protocol: "http:", hostname: "10.0.0.42", host: "10.0.0.42:3010", origin: "http://10.0.0.42:3010" },
      "http://10.0.0.8:3010",
    ),
  ).toBe("http://10.0.0.42:3010");
});

test("localhost falls back to the advertised LAN URL", () => {
  expect(
    lanOriginFromLocation(
      { protocol: "http:", hostname: "localhost", host: "localhost:3010", origin: "http://localhost:3010" },
      "http://10.0.0.42:3010",
    ),
  ).toBe("http://10.0.0.42:3010");
});

test("a loopback bind shows this computer only and drops a container address", () => {
  expect(homeNetworkDisplay({
    bind: "127.0.0.1",
    lanUrl: "http://172.30.0.2:3010",
  })).toEqual({ badge: "this-computer", url: "http://127.0.0.1:3010" });
});

test("On LAN requires a LAN bind and a reachable host", () => {
  expect(homeNetworkDisplay({
    bind: "0.0.0.0",
    lanUrl: "http://10.0.0.42:3010",
  })).toEqual({ badge: "on-lan", url: "http://10.0.0.42:3010" });
  expect(homeNetworkDisplay({
    bind: "0.0.0.0",
    lanUrl: "http://172.30.0.2:3010",
  })).toEqual({ badge: "none", url: "http://127.0.0.1:3010" });
});

test("copy link rewrites a backend :8010 advertisement to the UI :3010", () => {
  expect(uiLanUrl("http://127.0.0.1:8010")).toBe("http://127.0.0.1:3010");
  expect(uiLanUrl("http://10.0.0.42:8010")).toBe("http://10.0.0.42:3010");
  expect(uiLanUrl("http://10.0.0.42:3010")).toBe("http://10.0.0.42:3010");
});

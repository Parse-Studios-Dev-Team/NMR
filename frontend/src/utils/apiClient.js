import axios from "axios";
import { CLEARTEXT_LAN_MESSAGE, refusesCleartextCredentials } from "../auth/cleartextTransport.js";
import { isAppOnline } from "../offline/onlineFlag.js";
import { loadSnapshot, snapshotResponse } from "../offline/snapshotStore.js";
import { isStale } from "../offline/syncState.js";

const api = axios.create({
  baseURL: "",
  timeout: 90000,
});

api.interceptors.request.use((config) => {
  if (refusesCleartextCredentials()) {
    return Promise.reject(new Error(CLEARTEXT_LAN_MESSAGE));
  }
  const token = localStorage.getItem("accessToken");
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

api.interceptors.response.use(
  (response) => response,
  (error) => {
    if (error.response?.status === 401) {
      localStorage.removeItem("accessToken");
      if (window.location.pathname !== "/login" && import.meta.env.MODE !== "test") {
        window.location.assign("/login");
      }
    }
    return Promise.reject(error);
  },
);

export function optionalJsonFetcher(url) {
  return liveFetcher(url).catch((error) => {
    const status = error.response?.status;
    if (status === 403 || status === 404) {
      return null;
    }
    throw error;
  });
}

export function liveFetcher(url) {
  return api.get(url).then((response) => {
    if (typeof window !== "undefined") {
      window.dispatchEvent(new Event("nmr:online"));
    }
    return response.data;
  });
}

function preferSnapshot(url) {
  const snapshot = loadSnapshot();
  if (!snapshot) {
    return null;
  }
  if (!isAppOnline() || isStale(snapshot.savedAt)) {
    return snapshotResponse(url, snapshot);
  }
  return null;
}

export function swrAuthFetcher(url) {
  const cached = preferSnapshot(url);
  if (cached) {
    return Promise.resolve(cached);
  }
  return liveFetcher(url).catch((error) => {
    const fallback = snapshotResponse(url, loadSnapshot());
    if (fallback) {
      if (typeof window !== "undefined") {
        window.dispatchEvent(new Event("nmr:offline"));
      }
      return fallback;
    }
    if (!error.response && typeof window !== "undefined") {
      window.dispatchEvent(new Event("nmr:offline"));
    }
    throw error;
  });
}

export default api;

export const pct = (x: number) => `${Math.round(x * 100)}%`;

export const scoreTone = (score: number) => (score >= 70 ? "good" : score >= 40 ? "warn" : "bad");

export const confTone = (c: number) => (c >= 0.7 ? "good" : c >= 0.4 ? "warn" : "weak");

export const kindLabel: Record<string, string> = {
  official_api: "Official API",
  user_supplied_profile: "Profile you gave",
  web_page: "Web page",
  search_result: "Search snippet",
  profile_presence: "Public profile page",
};

export const hostOf = (url: string) => {
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return url;
  }
};

export const prettyValue = (v: string) => {
  if (!/^https?:\/\//.test(v)) return v;
  try {
    const u = new URL(v);
    return u.hostname.replace(/^www\./, "") + u.pathname.replace(/\/$/, "");
  } catch {
    return v;
  }
};

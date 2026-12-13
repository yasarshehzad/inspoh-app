import test from "node:test";
import assert from "node:assert/strict";
import crypto from "node:crypto";
import fs from "node:fs";
import {createRequire} from "node:module";

const require = createRequire(import.meta.url);
const capture = require("../x-utils.js");
const manifest = JSON.parse(fs.readFileSync(new URL("../manifest.json", import.meta.url), "utf8"));

test("manifest requests only local and X access", () => {
  assert.deepEqual(manifest.permissions.sort(), ["alarms", "storage"]);
  assert.equal(manifest.externally_connectable, undefined);
  assert.ok(!manifest.permissions.includes("cookies"));
  assert.ok(!manifest.permissions.includes("webRequest"));
  const hosts = manifest.host_permissions.join(" ");
  assert.doesNotMatch(hosts, /<all_urls>|\*:\/\//);
  assert.match(hosts, /127\.0\.0\.1:3434/);
  assert.match(manifest.key, /^MIIB/);
});

test("manifest key produces the fixed extension ID accepted by Inspoh", () => {
  const digest = crypto.createHash("sha256").update(Buffer.from(manifest.key, "base64")).digest("hex").slice(0, 32);
  const extensionId = [...digest].map((digit) => String.fromCharCode(97 + parseInt(digit, 16))).join("");
  assert.equal(extensionId, "mhgbakaknipemflkfjgonbhpadggblnd");
});

test("X status aliases deduplicate to one canonical identifier", () => {
  assert.deepEqual(capture.canonicalStatus("https://twitter.com/person/status/1234567890?s=20"), {
    id: "1234567890",
    url: "https://x.com/i/web/status/1234567890"
  });
  assert.equal(capture.canonicalStatus("https://x.com/person"), null);
  assert.equal(capture.canonicalStatus("https://example.com/person/status/1234567890"), null);
});

test("synthetic record keeps only bounded X media references", () => {
  const record = capture.recordFromParts({
    url: "https://x.com/person/status/1234567890",
    author: "@example",
    text: "Synthetic example.com post",
    datetime: "2026-10-01T12:00:00.000Z",
    media: [
      "https://pbs.twimg.com/media/synthetic.jpg",
      "https://example.com/private.jpg",
      "data:image/png;base64,private"
    ],
    quotedUrls: ["https://twitter.com/other/status/9876543210"]
  });
  assert.equal(record.id, "1234567890");
  assert.equal(record.text, "Synthetic example.com post");
  assert.equal(record.author.username, "example");
  assert.deepEqual(record.media.images, ["https://pbs.twimg.com/media/synthetic.jpg"]);
  assert.deepEqual(record.quotedPosts, [{url: "https://x.com/i/web/status/9876543210"}]);
  assert.equal(record.origin, "Inspoh Chrome extension");
  assert.equal("cookies" in record, false);
  assert.equal("headers" in record, false);
});

test("rendered bookmark fixture extracts post text, author, date and poster", () => {
  const link = {
    href: "https://x.com/example/status/1234567890",
    getAttribute(name) {
      return name === "href" ? "/example/status/1234567890" : null;
    }
  };
  const author = {innerText: "Example Author @example"};
  const text = {innerText: "A synthetic saved idea from example.com"};
  const time = {getAttribute: () => "2026-10-01T12:00:00.000Z"};
  const image = {currentSrc: "https://pbs.twimg.com/media/synthetic.jpg", src: ""};
  const video = {poster: "https://pbs.twimg.com/ext_tw_video_thumb/123/thumb.jpg"};
  const article = {
    querySelectorAll(selector) {
      if (selector.includes("a[href")) return [link];
      if (selector.includes("pbs.twimg.com/media")) return [image];
      if (selector === "video[poster]") return [video];
      return [];
    },
    querySelector(selector) {
      if (selector.includes("tweetText")) return text;
      if (selector.includes("User-Name")) return author;
      if (selector.startsWith("time")) return time;
      return null;
    }
  };
  const record = capture.extractArticle(article);
  assert.equal(record.url, "https://x.com/i/web/status/1234567890");
  assert.equal(record.text, "A synthetic saved idea from example.com");
  assert.equal(record.postCreatedAt, "2026-10-01T12:00:00.000Z");
  assert.equal(record.media.images.length, 2);
});

test("rendered author text keeps display name and handle separate", () => {
  const record = capture.recordFromParts({url: "https://x.com/example/status/1234567890", author: "Example Author@example·2h"});
  assert.equal(record.author.username, "example");
  assert.equal(record.author.displayName, "Example Author");
  const bare = capture.recordFromParts({url: "https://x.com/example/status/1234567890", author: "@solo"});
  assert.deepEqual(record.author.username, "example");
  assert.equal(bare.author.username, "solo");
});

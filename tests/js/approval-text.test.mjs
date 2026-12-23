// What the approve/deny card says, apart from when it says it.
import assert from "node:assert/strict";
import test from "node:test";

import { describeMissed, showHidden } from "../../companion/dashboard/static/world/approval-state.js";

const ok = data => ({ ok: true, status: 200, data });
const fail = (status, detail = "") => ({ ok: false, status, data: status ? { detail } : null });

test("a missed answer is only called unused when that is certain", () => {
  for (const [decision, word] of [["allow", "approval"], ["deny", "denial"]]) {
    for (const result of [fail(409), fail(409, "EXPIRED"), fail(404), fail(401), fail(403)]) {
      assert.match(describeMissed(decision, result), new RegExp(`^Your ${word} was not used`));
    }
    for (const result of [fail(0), fail(500), fail(502), fail(422), ok(null), ok({ ok: true, decision: "other" })]) {
      const message = describeMissed(decision, result);
      assert.match(message, new RegExp(`unknown whether your ${word} was used`));
      assert.doesNotMatch(message, /not used/);
    }
  }
  assert.match(describeMissed("deny", fail(0)), /^No contact with Rafiq\./);
});

test("characters that hide or reorder text are spelled out", () => {
  assert.equal(showHidden("a\u202Eb\u2066c\u200Bd\u00A0e\u001Bf\rg\u3164h\uFE0Fi"),
    "a⟨U+202E⟩b⟨U+2066⟩c⟨U+200B⟩d⟨U+00A0⟩e⟨U+001B⟩f⟨U+000D⟩g⟨U+3164⟩h⟨U+FE0F⟩i");
  assert.equal(showHidden("\u{E0041}\u2028\uD800"), "⟨U+E0041⟩⟨U+2028⟩⟨U+D800⟩");
  const plain = "git commit -m 'é 你好 😀'\n\tnext  line <b>&amp;</b>";
  assert.equal(showHidden(plain), plain);
  assert.equal(showHidden("a\r\nb"), "a\nb");
});

test("stacked and stray marks are spelled out, accents are not", () => {
  assert.equal(showHidden("x\u0333\u0332\u0333\u0332y"), "x\u0333\u0332\u0333⟨U+0332⟩y");
  assert.equal(showHidden("\u0301a \u0301\uFFFC\u20DD"), "⟨U+0301⟩a ⟨U+0301⟩⟨U+FFFC⟩⟨U+20DD⟩");
  for (const plain of ["e\u0302\u0301", "नमस्ते", "ที่นี่", "שָׁלוֹם"]) assert.equal(showHidden(plain), plain);
});

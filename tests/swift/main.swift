// The iPhone app and the PC must turn an email and password into the same keys.
// The expected values come from pc/link.py and are also checked by tests/test_account.py.
let k = AccountKeys.derive(email: "  Sam@Example.com ", password: "pa\u{308}ssword 123")!   // decomposed on purpose
precondition(k.room == "ae87046bac5dedcbb710e75828a339f44dd1e4cde", "room differs: \(k.room)")
precondition(k.key == "51b059f768d50e9a59f046795a9e5f7ca33165067c50f02ae1acf779d971e3dd", "key differs")
precondition(AccountKeys.proof(key: k.key, side: "phone", ts: "1700000000", nonce: "abcdefghijklmnop")
    == "52212570551443a7c23eb3fab24e0d37e02be7b4d14507d2e802d74cec78bde8", "proof differs")
print("Swift keys match Python")

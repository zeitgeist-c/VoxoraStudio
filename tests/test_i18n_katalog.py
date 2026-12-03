"""AUD-VOX-001: tum 13 dil katalogu yuklenmeli, sessiz kayip olmamali."""
import unittest

import i18n


class TestI18nKatalog(unittest.TestCase):
    def test_tum_kataloglar_yuklendi(self):
        self.assertEqual(i18n.LOAD_ERRORS, [])
        beklenen = {"en", "tr", "de", "es", "fr", "it", "pt-BR",
                    "ru", "pl", "nl", "zh-CN", "ja", "ko"}
        self.assertEqual(set(i18n.TABLES.keys()), beklenen)
        for kod in beklenen - {"tr"}:
            self.assertGreater(len(i18n.TABLES[kod]), 200, kod)

    def test_temsilci_ceviri_13_dilde(self):
        anahtar = "Ses Üretim Stüdyosu"
        for kod in ("de", "es", "fr", "it", "pt-BR",
                    "ru", "pl", "nl", "zh-CN", "ja", "ko"):
            i18n.set_language(kod)
            cikti = i18n.t(anahtar)
            self.assertNotEqual(cikti, anahtar, kod)
        i18n.set_language("en")


if __name__ == "__main__":
    unittest.main()

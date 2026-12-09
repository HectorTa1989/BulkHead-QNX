# SPDX-License-Identifier: Apache-2.0
"""Tests for train.py. Stdlib runner:  cd host/training && python3 -m unittest
(or from the repo root:  python3 -m unittest discover -s host/training)."""
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import numpy as np  # noqa: E402

import train as T  # noqa: E402

REPO = T.REPO_ROOT
HEADER = REPO / "guest/common/nn_weights.h"
GOLDEN_INC = REPO / "guest/tests/nn_golden.inc"
METRICS = HERE / "out/metrics.json"
GOLDEN = HERE / "out/golden.json"

# tiny and fast: a couple of epochs on a few thousand samples
TINY = T.Config(seed=3, epochs=2, n_train=2048, n_val=256, n_test=512, batch_size=128)


def parse_header(text):
    dims = {m.group(1): int(m.group(2)) for m in re.finditer(r"constexpr int (NN_\w+) = (\d+);", text)}
    arrays = {}
    for m in re.finditer(r"static constexpr float (NN_\w+)\[([^\]]*)\] = \{(.*?)\};", text, re.S):
        vals = [float(tok.strip().rstrip("f")) for tok in m.group(3).replace("\n", " ").split(",") if tok.strip()]
        arrays[m.group(1)] = np.array(vals, dtype=np.float32)
    return dims, arrays


def params_from_header(dims, arrays):
    h = (dims["NN_H1"], dims["NN_H2"], dims["NN_H3"])
    ins = (dims["NN_IN"], h[0], h[1])
    p = {}
    for k in (1, 2, 3):
        p[f"W{k}"] = arrays[f"NN_W{k}"].reshape(h[k - 1], ins[k - 1])
        p[f"b{k}"] = arrays[f"NN_B{k}"]
        p[f"HW{k}"] = arrays[f"NN_HW{k}"]
        p[f"HB{k}"] = arrays[f"NN_HB{k}"]
    return p


def header_comment(text, key):
    m = re.search(rf"^// {key}:\s+(\S+)", text, re.M)
    return m.group(1) if m else None


class TestTask(unittest.TestCase):
    def test_label_matches_protocol_formula(self):
        # PROTOCOL.md section 2: clamp((vc^2 / (2*max(range,0.5))) / 8, 0, 1)
        self.assertAlmostEqual(float(T.risk_label(np.float64(90.0), np.float64(20.0))), 400.0 / 180.0 / 8.0, places=12)
        self.assertEqual(float(T.risk_label(np.float64(2.0), np.float64(30.0))), 1.0)       # saturates
        self.assertEqual(float(T.risk_label(np.float64(50.0), np.float64(0.0))), 0.0)
        self.assertEqual(float(T.risk_label(np.float64(50.0), np.float64(-1.0))), 0.0)      # vc = max(closing, 0)
        self.assertAlmostEqual(float(T.risk_label(np.float64(0.1), np.float64(1.0))),       # range floor 0.5
                               1.0 / (2 * 0.5) / 8.0, places=12)

    def test_features_normalisation(self):
        x = T.features(np.array([100.0]), np.array([30.0]), np.array([-3.0]))
        np.testing.assert_allclose(x, [[1.0, 1.0, 0.0]])

    def test_sampler_respects_domain(self):
        cfg = T.Config()
        rng = np.random.default_rng(0)
        r, v, vc, st = T.sample_clean(rng, 20000, cfg)
        self.assertTrue((r >= 2.0).all() and (r <= 120.0).all())
        self.assertTrue((v >= 0.0).all() and (v <= 30.0).all())
        self.assertTrue((vc >= 0.0).all() and (vc <= v + 1e-12).all())
        self.assertTrue((vc[st] == v[st]).all())
        self.assertTrue((vc[~st] < v[~st]).mean() > 0.99)
        self.assertAlmostEqual(float(st.mean()), cfg.p_stationary, delta=0.02)

    def test_noise_has_protocol_sigma(self):
        cfg = T.Config()
        rng = np.random.default_rng(1)
        r = np.full(200000, 50.0)
        v = np.full(200000, 20.0)
        vc = np.full(200000, 20.0)
        rn, vn, vcn = T.add_noise(rng, r, v, vc, cfg)
        self.assertAlmostEqual(float(np.std(rn - r)), 0.2, delta=0.005)
        self.assertAlmostEqual(float(np.std(vcn - vc)), 0.1, delta=0.003)
        self.assertTrue((vn == v).all())


class TestGradients(unittest.TestCase):
    def test_analytic_gradient_matches_finite_differences(self):
        rng = np.random.default_rng(5)
        p = T.init_params(rng, (4, 5, 6))
        for k in (1, 2, 3):                      # keep every head's pre-clamp output inside (0,1)
            p[f"HW{k}"] *= 0.05
            p[f"HB{k}"][:] = 0.5
        x = rng.uniform(0.1, 1.0, (16, 3))
        y = rng.uniform(0.2, 0.8, 16)
        _, preds = T.forward64(p, x)
        for pr in preds:
            self.assertTrue(((pr > 0.0) & (pr < 1.0)).all())
        _, g = T.loss_and_grads(p, x, y)
        eps = 1e-6
        for key in T.PARAM_ORDER:
            flat = p[key].reshape(-1)
            for i in range(0, flat.size, max(flat.size // 5, 1)):
                old = flat[i]
                flat[i] = old + eps
                lp, _ = T.loss_and_grads(p, x, y)
                flat[i] = old - eps
                lm, _ = T.loss_and_grads(p, x, y)
                flat[i] = old
                num = (lp - lm) / (2 * eps)
                self.assertAlmostEqual(num, g[key].reshape(-1)[i], delta=1e-6 + 1e-4 * abs(num), msg=f"{key}[{i}]")

    def test_float32_reference_matches_float64_forward(self):
        rng = np.random.default_rng(6)
        p = T.init_params(rng, (8, 16, 32))
        r, v, vc, _ = T.sample_clean(rng, 200, T.Config())
        _, ref = T.forward64(p, T.features(r, v, vc))
        out = T.forward_f32(T.to_f32(p), r, v, vc)
        for k in range(3):
            np.testing.assert_allclose(out[:, k], ref[k], atol=2e-5)


class TestDeterminism(unittest.TestCase):
    def test_same_seed_same_weights_hash(self):
        p1, h1, _ = T.train(TINY)
        p2, h2, _ = T.train(TINY)
        self.assertEqual(T.weights_sha256(T.to_f32(p1)), T.weights_sha256(T.to_f32(p2)))
        self.assertEqual(h1, h2)

    def test_different_seed_different_weights(self):
        p1, _, _ = T.train(TINY)
        p2, _, _ = T.train(T.Config(**{**T.config_dict(TINY), "seed": 4, "hidden": TINY.hidden}))
        self.assertNotEqual(T.weights_sha256(T.to_f32(p1)), T.weights_sha256(T.to_f32(p2)))

    def test_config_hash_depends_on_config(self):
        a = T.config_sha256(T.Config())
        self.assertEqual(a, T.config_sha256(T.Config()))
        self.assertNotEqual(a, T.config_sha256(T.Config(seed=2)))
        self.assertNotEqual(a, T.config_sha256(T.Config(epochs=T.Config().epochs + 1)))


class TestExport(unittest.TestCase):
    def test_pipeline_writes_consistent_artefacts(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            T.run(TINY, d / "nn_weights.h", d / "nn_golden.inc", d / "out", verbose=False, enforce=False)
            text = (d / "nn_weights.h").read_text()
            dims, arrays = parse_header(text)
            h1, h2, h3 = TINY.hidden
            self.assertEqual((dims["NN_IN"], dims["NN_H1"], dims["NN_H2"], dims["NN_H3"]), (3, h1, h2, h3))
            expect = {"NN_W1": h1 * 3, "NN_B1": h1, "NN_HW1": h1, "NN_HB1": 1,
                      "NN_W2": h2 * h1, "NN_B2": h2, "NN_HW2": h2, "NN_HB2": 1,
                      "NN_W3": h3 * h2, "NN_B3": h3, "NN_HW3": h3, "NN_HB3": 1}
            self.assertEqual({k: v.size for k, v in arrays.items()}, expect)
            self.assertIn("SPDX-License-Identifier: Apache-2.0", text.splitlines()[0])
            self.assertIn("GENERATED", text)
            self.assertEqual(header_comment(text, "seed"), str(TINY.seed))
            self.assertEqual(header_comment(text, "config_sha256"), T.config_sha256(TINY))
            p = params_from_header(dims, arrays)
            self.assertEqual(header_comment(text, "weights_sha256"), T.weights_sha256(p))

            gold = json.loads((d / "out/golden.json").read_text())
            self.assertGreaterEqual(len(gold["vectors"]), 50)
            inc = (d / "nn_golden.inc").read_text()
            rows = re.findall(r"^\s*\{([^}]*)\},$", inc, re.M)
            self.assertEqual(len(rows), len(gold["vectors"]))
            self.assertEqual(int(re.search(r"NN_GOLDEN_N = (\d+);", inc).group(1)), len(rows))
            self.assertTrue(all(len(r.split(",")) == 6 for r in rows))
            self.assertTrue(json.loads((d / "out/metrics.json").read_text())["mae_per_head"])

    def test_float_literals_roundtrip_exactly(self):
        rng = np.random.default_rng(7)
        for x in np.concatenate([rng.normal(size=1000) * 10.0 ** rng.integers(-8, 4, 1000),
                                 [0.0, 1.0, -1.0, 1e-30, 3e38]]).astype(np.float32):
            s = T.fmt_f32(x)
            self.assertTrue(s.endswith("f"))
            self.assertEqual(np.float32(float(s[:-1])), x)
            self.assertTrue("." in s or "e" in s)  # valid C++ float literal


class TestCommittedArtefacts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.metrics = json.loads(METRICS.read_text())
        cls.gold = json.loads(GOLDEN.read_text())
        cls.header = HEADER.read_text()
        cls.dims, cls.arrays = parse_header(cls.header)
        cls.p32 = params_from_header(cls.dims, cls.arrays)

    def test_head_mae_ordering_with_clear_margin(self):
        m = self.metrics["metrics"]
        maes = T.head_maes(m)
        self.assertGreater(maes[0], maes[1])
        self.assertGreater(maes[1], maes[2])
        T.check_ordering(m)  # ratio >= MIN_MARGIN_RATIO between consecutive heads
        self.assertEqual(maes, self.metrics["mae_per_head"])

    def test_ordering_also_on_confirmation_set_and_slices(self):
        c = self.metrics["metrics"]["confirmation_set_mae_per_head"]
        self.assertGreater(c[0], c[1] * T.MIN_MARGIN_RATIO)
        self.assertGreater(c[1], c[2] * T.MIN_MARGIN_RATIO)
        for slice_key in ("mae_stationary_obstacle", "mae_lead_vehicle"):
            s = [self.metrics["metrics"]["heads"][f"head{k}"][slice_key] for k in (1, 2, 3)]
            self.assertGreater(s[0], s[1], slice_key)
            self.assertGreater(s[1], s[2], slice_key)

    def test_heads_beat_trivial_baselines(self):
        m = self.metrics["metrics"]
        self.assertLess(T.head_maes(m)[0], 0.1 * m["baselines"]["predict_train_median_mae"])

    def test_hashes_are_consistent_across_artefacts(self):
        cfg_dict = dict(self.metrics["config"])
        cfg_dict["hidden"] = tuple(cfg_dict["hidden"])
        cfg = T.Config(**cfg_dict)
        self.assertEqual(T.config_sha256(cfg), self.metrics["config_sha256"])
        self.assertEqual(header_comment(self.header, "config_sha256"), self.metrics["config_sha256"])
        self.assertEqual(self.gold["config_sha256"], self.metrics["config_sha256"])
        self.assertEqual(header_comment(self.header, "seed"), str(self.metrics["seed"]))
        wsha = T.weights_sha256(self.p32)
        self.assertEqual(header_comment(self.header, "weights_sha256"), wsha)
        self.assertEqual(self.metrics["weights_sha256"], wsha)
        self.assertEqual(self.gold["weights_sha256"], wsha)
        self.assertEqual(tuple(self.metrics["config"]["hidden"]),
                         (self.dims["NN_H1"], self.dims["NN_H2"], self.dims["NN_H3"]))

    def test_committed_golden_matches_reference_forward_of_committed_weights(self):
        vs = self.gold["vectors"]
        self.assertGreaterEqual(len(vs), 50)
        ins = np.array([[v["range"], v["own_v"], v["closing"]] for v in vs], dtype=np.float32)
        out = T.forward_f32(self.p32, ins[:, 0], ins[:, 1], ins[:, 2])
        exp = np.array([v["head"] for v in vs], dtype=np.float32)
        np.testing.assert_array_equal(out, exp)

    def test_committed_inc_matches_golden_json(self):
        rows = re.findall(r"^\s*\{([^}]*)\},$", GOLDEN_INC.read_text(), re.M)
        vs = self.gold["vectors"]
        self.assertEqual(len(rows), len(vs))
        for row, v in zip(rows, vs):
            vals = [np.float32(float(t.strip().rstrip("f"))) for t in row.split(",")]
            want = [v["range"], v["own_v"], v["closing"]] + v["head"]
            self.assertEqual([float(x) for x in vals], [float(np.float32(w)) for w in want])


if __name__ == "__main__":
    unittest.main()

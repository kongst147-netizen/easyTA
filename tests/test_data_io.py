import builtins
import hashlib
import json
import os
import tempfile
import time
import types
import unittest
import warnings

import numpy as np

from ta_analyzer.core import data as core_data
from ta_analyzer.core.pipeline import apply_pipeline_steps
from ta_analyzer.io import sources


ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SYNTHETIC_CSV = os.path.join(ROOT_DIR, "examples", "synthetic-ta.csv")
BGSUB_RECIPE = os.path.join(ROOT_DIR, "examples", "background-subtraction.tas")


def _reference_parse_csv(path):
    """Exact pre-optimization parse_csv logic using _parse_matrix as reference."""
    with open(path, "rb") as handle:
        raw = handle.read()
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    raw_lines = raw.splitlines()

    candidates = [raw_lines]
    unquoted_rows = core_data._unquote_rows(raw_lines)
    if unquoted_rows != raw_lines:
        candidates.append(unquoted_rows)
    single_cell = core_data._unquote_single_cell(raw)
    if single_cell is not None and single_cell != raw_lines:
        candidates.append(single_cell)

    for lines in candidates:
        for delimiter in core_data.CSV_DELIMITERS:
            matrix = core_data._parse_matrix(lines, delimiter)
            if matrix is not None:
                return matrix[0, 1:], matrix[1:, 0], matrix[1:, 1:]
    raise ValueError(
        "CSV 格式不符合要求：需要至少 2 行 2 列的数字矩阵"
        "（已尝试逗号 / 制表符 / 分号分隔与引号单元格导出）。")


class ParseCsvParityTests(unittest.TestCase):
    def _assert_matches_reference(self, path, expected_fast_delim=None):
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            got = core_data.parse_csv(path)
        deprecations = [
            w for w in caught if issubclass(w.category, DeprecationWarning)
        ]
        self.assertEqual(deprecations, [])

        ref = _reference_parse_csv(path)
        for got_arr, ref_arr in zip(got, ref):
            self.assertTrue(
                np.array_equal(got_arr, ref_arr, equal_nan=True),
                f"Mismatch for {path}: got={got_arr!r}, ref={ref_arr!r}",
            )

        if expected_fast_delim is not None:
            with open(path, "rb") as handle:
                raw = handle.read()
            if raw.startswith(b"\xef\xbb\xbf"):
                raw = raw[3:]
            raw_lines = raw.splitlines()
            self.assertEqual(core_data._sniff_delimiter(raw_lines), expected_fast_delim)
            fast_mat = core_data._parse_matrix_fast(raw_lines, expected_fast_delim)
            self.assertIsNotNone(fast_mat)

    def test_synthetic_ta_csv_parity(self):
        self._assert_matches_reference(SYNTHETIC_CSV, expected_fast_delim=b",")

    def test_delimiters_bom_crlf_blanks_and_special_numbers(self):
        cases = [
            ("comma_bom_crlf.csv", b"\xef\xbb\xbf\r\n nan , -5 , 0.0 , 1e2 \r\n\r\n 500 , 1.5 , NaN , -inf \r\n 550 , inf , -0.25 , 2.5e-3 \r\n", b","),
            ("tab_delim.csv", b"nan\t-1\t0\t1\n400\t0.1\t0.2\t0.3\n500\t-0.1\t0.0\t0.4\n", b"\t"),
            ("semicolon_delim.csv", b"nan; -1.0; 2.0\r\n500; 1.25e-2; -inf\r\n600; nan; 0\r\n", b";"),
            ("trailing_comment_diff_cols.csv", b"nan,0,1,2\n500,1,2,3\n510,4,5,6\n# Instrument: Helios\nMeta: 1,2\n", b","),
            ("trailing_non_numeric_same_cols.csv", b"nan,0,1,2\n500,1,2,3\n510,4,5,6\nfoo,bar,baz,qux\n700,7,8,9\n", None),
            ("tab_with_comma_in_trailing_row.csv", b"nan\t0\t1\n500\t1\t2\n510\t3\t4\na,b\tc\td\n", None),
            ("quoted_cells_escaped.csv", b'"nan","0","1"\n"500","1.5","2.5"\n"510","3.5","4.5"\n', None),
            ("quoted_per_row.csv", b'"nan\t0\t1"\n"500\t1.5\t2.5"\n"510\t3.5\t4.5"\n', None),
            ("quoted_single_cell.csv", b'"nan\t0\t1\n500\t1.5\t2.5\n510\t3.5\t4.5"\n', None),
            ("quoted_with_escaped_quotes.csv", b'"nan,0,1\n500,1.5,2.5\n""note"",""a"",""b"""\n', None),
            ("python_underscores.csv", b"nan,0,1_000\n500,1_0,2_5\n600,3_0,4_5\n", None),
            ("empty_cell_middle_after_valid.csv", b"nan,0,1\n500,1,2\n510,3,\n520,4,5\n", None),
            ("empty_cell_consecutive_seps.csv", b"nan,0,1\n500,1,2\n510,,3\n520,4,5\n", None),
            ("empty_cell_whitespace_only.csv", b"nan,0,1\n500,1,2\n510, ,3\n520,4,5\n", None),
            ("empty_cell_leading_sep.csv", b"nan,0,1\n500,1,2\n,3,4\n520,5,6\n", None),
            ("embedded_space_cell.csv", b"nan,0,1\n500,1,2\n510,1 2,3\n520,4,5\n", None),
            ("non_ascii_trailing_row.csv", b"nan,0,1\n500,1,2\n510,3,4\n\xe6\xb3\xa2\xe9\x95\xbf,5,6\n", None),
            ("nbsp_malformed_row_then_valid.csv", b"nan,0,1\n500,1,2\n510,\xa03,4\n520,5,6\n", None),
            ("ctrl_1c_malformed_row_then_valid.csv", b"nan,0,1\n500,1,2\n510,\x1c3,4\n520,5,6\n", None),
            ("ctrl_1d_malformed_row_then_valid.csv", b"nan,0,1\n500,1,2\n510,\x1d3,4\n520,5,6\n", None),
            ("ctrl_1e_malformed_row_then_valid.csv", b"nan,0,1\n500,1,2\n510,\x1e3,4\n520,5,6\n", None),
            ("ctrl_1f_malformed_row_then_valid.csv", b"nan,0,1\n500,1,2\n510,\x1f3,4\n520,5,6\n", None),
            ("tab_in_comma_row.csv", b"nan,0,1\n500,1,2\n510,\t3,4\n520,5,6\n", None),
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            for name, payload, expected_delim in cases:
                with self.subTest(case=name):
                    path = os.path.join(tmpdir, name)
                    with open(path, "wb") as handle:
                        handle.write(payload)
                    self._assert_matches_reference(path, expected_fast_delim=expected_delim)

    def test_invalid_inputs_raise_exact_value_error(self):
        expected_msg = (
            "CSV 格式不符合要求：需要至少 2 行 2 列的数字矩阵"
            "（已尝试逗号 / 制表符 / 分号分隔与引号单元格导出）。"
        )
        invalid_payloads = [
            b"",
            b"nan,0,1\n",
            b"nan\n500\n510\n",
            b"wl,t0,t1\n500,1,2\n",
            b"nan,0,1\n500,,2\n",
            b"nan,0,1\n500, ,2\n",
            b"nan,0,1\n500,1 2,3\n",
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            for idx, payload in enumerate(invalid_payloads):
                with self.subTest(idx=idx):
                    path = os.path.join(tmpdir, f"invalid_{idx}.csv")
                    with open(path, "wb") as handle:
                        handle.write(payload)
                    with warnings.catch_warnings(record=True) as caught:
                        warnings.simplefilter("always")
                        with self.assertRaises(ValueError) as ctx:
                            core_data.parse_csv(path)
                    self.assertEqual(str(ctx.exception), expected_msg)
                    deprecations = [
                        w for w in caught
                        if issubclass(w.category, DeprecationWarning)
                    ]
                    self.assertEqual(deprecations, [])

    def test_large_matrix_parity_and_speed_benchmark(self):
        rng = np.random.default_rng(20261125)
        n_wl, n_t = 1024, 500
        matrix = np.empty((n_wl + 1, n_t + 1), dtype=float)
        matrix[0, 0] = np.nan
        matrix[0, 1:] = np.linspace(-5.0, 100.0, n_t)
        matrix[1:, 0] = np.linspace(400.0, 800.0, n_wl)
        matrix[1:, 1:] = rng.normal(0.0, 0.01, size=(n_wl, n_t))

        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "large_1024x500.csv")
            np.savetxt(path, matrix, delimiter=",", fmt="%.8g")

            with open(path, "rb") as handle:
                raw_lines = handle.read().splitlines()

            t0 = time.perf_counter()
            times_fast, wl_fast, data_fast = core_data.parse_csv(path)
            fast_sec = time.perf_counter() - t0

            t1 = time.perf_counter()
            slow_matrix = core_data._parse_matrix(raw_lines, b",")
            slow_sec = time.perf_counter() - t1

            self.assertIsNotNone(slow_matrix)
            self.assertEqual(data_fast.shape, (n_wl, n_t))
            self.assertTrue(np.array_equal(times_fast, slow_matrix[0, 1:], equal_nan=True))
            self.assertTrue(np.array_equal(wl_fast, slow_matrix[1:, 0], equal_nan=True))
            self.assertTrue(np.array_equal(data_fast, slow_matrix[1:, 1:], equal_nan=True))
            print(
                f"\n[benchmark 1024x500] parse_csv={fast_sec * 1000:.2f} ms, "
                f"_parse_matrix={slow_sec * 1000:.2f} ms "
                f"(speedup={slow_sec / max(fast_sec, 1e-9):.1f}x)"
            )


class SourcesSha256CacheTests(unittest.TestCase):
    def setUp(self):
        sources.clear_sha256_cache()

    def tearDown(self):
        sources.clear_sha256_cache()

    def test_repeated_calls_hit_cache_without_disk_read(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "sample.csv")
            payload = b"nan,0,1\n500,0.1,0.2\n"
            with open(path, "wb") as handle:
                handle.write(payload)
            expected = hashlib.sha256(payload).hexdigest()

            real_open = builtins.open
            open_calls = []

            def counting_open(file, *args, **kwargs):
                open_calls.append(os.path.abspath(file))
                return real_open(file, *args, **kwargs)

            orig_open = builtins.open
            builtins.open = counting_open
            try:
                self.assertEqual(sources.file_sha256(path), expected)
                self.assertEqual(len(open_calls), 1)
                self.assertEqual(sources.file_sha256(path), expected)
                rec = sources.source_file_record(path)
                self.assertEqual(rec["sha256"], expected)
                self.assertEqual(rec["size"], len(payload))
                self.assertIsInstance(rec["mtime"], float)
                self.assertEqual(len(open_calls), 1)
            finally:
                builtins.open = orig_open

    def test_file_modification_invalidates_cache_size_and_mtime_ns(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "mutable.csv")
            first = b"AAAA1111"
            with open(path, "wb") as handle:
                handle.write(first)
            h1 = sources.file_sha256(path)
            self.assertEqual(h1, hashlib.sha256(first).hexdigest())

            # Different size -> cache miss and updated hash
            second = b"BBBB222299"
            with open(path, "wb") as handle:
                handle.write(second)
            h2 = sources.file_sha256(path)
            self.assertEqual(h2, hashlib.sha256(second).hexdigest())
            self.assertNotEqual(h2, h1)

            # Same size with bumped st_mtime_ns -> cache miss and updated hash
            st_before = os.stat(path)
            third = b"CCCC333300"
            self.assertEqual(len(third), len(second))
            with open(path, "wb") as handle:
                handle.write(third)
            os.utime(path, ns=(st_before.st_atime_ns, st_before.st_mtime_ns + 1_000_000))
            h3 = sources.file_sha256(path)
            self.assertEqual(h3, hashlib.sha256(third).hexdigest())
            self.assertNotEqual(h3, h2)

    def test_missing_file_returns_none_and_not_cached(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            missing = os.path.join(tmpdir, "does_not_exist.csv")
            rec = sources.source_file_record(missing)
            self.assertEqual(
                rec,
                {
                    "path": os.path.abspath(missing),
                    "size": None,
                    "mtime": None,
                    "sha256": None,
                },
            )
            self.assertIsNone(sources.file_sha256(missing))
            self.assertEqual(len(sources._SHA256_CACHE), 0)

    def test_cache_eviction_and_clear(self):
        orig_max = sources._SHA256_CACHE_MAX
        sources._SHA256_CACHE_MAX = 2
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                paths = []
                for idx in range(3):
                    p = os.path.join(tmpdir, f"f{idx}.bin")
                    with open(p, "wb") as handle:
                        handle.write(f"payload-{idx}".encode("ascii"))
                    paths.append(p)
                    sources.file_sha256(p)

                self.assertEqual(len(sources._SHA256_CACHE), 2)
                cached_paths = {key[0] for key in sources._SHA256_CACHE.keys()}
                self.assertNotIn(os.path.normcase(os.path.abspath(paths[0])), cached_paths)
                self.assertIn(os.path.normcase(os.path.abspath(paths[1])), cached_paths)
                self.assertIn(os.path.normcase(os.path.abspath(paths[2])), cached_paths)

                sources.clear_sha256_cache()
                self.assertEqual(len(sources._SHA256_CACHE), 0)
        finally:
            sources._SHA256_CACHE_MAX = orig_max

    def test_preserved_mtime_replace_and_inplace_recompute(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "target.csv")
            replacement = os.path.join(tmpdir, "replacement.csv")
            with open(path, "wb") as handle:
                handle.write(b"first")
            st_first = os.stat(path)
            self.assertEqual(
                sources.file_sha256(path),
                hashlib.sha256(b"first").hexdigest(),
            )

            # Same-size os.replace with identical st_mtime_ns must invalidate cache via inode/ctime.
            with open(replacement, "wb") as handle:
                handle.write(b"other")
            os.utime(replacement, ns=(st_first.st_atime_ns, st_first.st_mtime_ns))
            os.replace(replacement, path)
            self.assertEqual(
                sources.file_sha256(path),
                hashlib.sha256(b"other").hexdigest(),
            )

            # Same-size in-place rewrite with preserved timestamps is caught by use_cache=False
            # and refreshes the cache for subsequent cached callers.
            st_second = os.stat(path)
            with open(path, "wb") as handle:
                handle.write(b"third")
            os.utime(path, ns=(st_second.st_atime_ns, st_second.st_mtime_ns))
            rec = sources.source_file_record(path, use_cache=False)
            expected_third = hashlib.sha256(b"third").hexdigest()
            self.assertEqual(rec["sha256"], expected_third)
            self.assertEqual(sources.file_sha256(path), expected_third)

    def test_swap_during_hashing_retries_or_returns_none_without_caching(self):
        def _fake_stat(dev, ino, size, mtime_ns, ctime_ns):
            return types.SimpleNamespace(
                st_dev=dev,
                st_ino=ino,
                st_size=size,
                st_mtime=mtime_ns / 1e9,
                st_mtime_ns=mtime_ns,
                st_ctime_ns=ctime_ns,
                st_birthtime_ns=ctime_ns,
            )

        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "swap.csv")
            real_payload = b"REAL_PAYLOAD"
            swap_payload = b"SWAP_OTHER!!"
            with open(path, "wb") as handle:
                handle.write(real_payload)

            stat_a = _fake_stat(1, 100, len(real_payload), 1000, 2000)
            stat_b = _fake_stat(1, 200, len(swap_payload), 1000, 3000)
            orig_stat = sources.os.stat
            orig_fstat = sources.os.fstat
            orig_open = builtins.open
            real_open = orig_open

            # Scenario 1: transient swap on attempt 1 -> retry on attempt 2 succeeds.
            sources.clear_sha256_cache()
            state = {"opens": 0, "stats": 0}

            def mock_stat_retry(p):
                if os.path.abspath(p) != os.path.abspath(path):
                    return orig_stat(p)
                state["stats"] += 1
                return stat_a

            def mock_fstat_retry(fd):
                return stat_b if state["opens"] == 1 else stat_a

            def mock_open_retry(p, *args, **kwargs):
                if os.path.abspath(p) == os.path.abspath(path):
                    state["opens"] += 1
                    if state["opens"] == 1:
                        return real_open(os.path.join(tmpdir, "swap_other.bin"), "rb")
                return real_open(p, *args, **kwargs)

            with open(os.path.join(tmpdir, "swap_other.bin"), "wb") as handle:
                handle.write(swap_payload)

            sources.os.stat = mock_stat_retry
            sources.os.fstat = mock_fstat_retry
            builtins.open = mock_open_retry
            try:
                rec = sources.source_file_record(path)
                self.assertEqual(rec["sha256"], hashlib.sha256(real_payload).hexdigest())
                self.assertEqual(rec["size"], len(real_payload))
                self.assertEqual(state["opens"], 2)
                self.assertEqual(len(sources._SHA256_CACHE), 1)
            finally:
                sources.os.stat = orig_stat
                sources.os.fstat = orig_fstat
                builtins.open = orig_open

            # Scenario 2: persistent swap across both attempts -> sha256=None and nothing cached.
            sources.clear_sha256_cache()
            sources.os.stat = lambda p: stat_a if os.path.abspath(p) == os.path.abspath(path) else orig_stat(p)
            sources.os.fstat = lambda fd: stat_b
            builtins.open = lambda p, *a, **kw: real_open(os.path.join(tmpdir, "swap_other.bin"), "rb") if os.path.abspath(p) == os.path.abspath(path) else real_open(p, *a, **kw)
            try:
                rec = sources.source_file_record(path)
                self.assertIsNone(rec["sha256"])
                self.assertEqual(rec["size"], len(real_payload))
                self.assertIsNone(sources.file_sha256(path))
                self.assertEqual(len(sources._SHA256_CACHE), 0)
            finally:
                sources.os.stat = orig_stat
                sources.os.fstat = orig_fstat
                builtins.open = orig_open

    def test_zero_chunk_does_not_poison_cache(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "nonempty.csv")
            payload = b"nan,0,1\n500,1,2\n"
            with open(path, "wb") as handle:
                handle.write(payload)

            empty_digest = sources.file_sha256(path, chunk=0)
            self.assertEqual(empty_digest, hashlib.sha256(b"").hexdigest())
            self.assertEqual(len(sources._SHA256_CACHE), 0)

            full_digest = sources.file_sha256(path)
            self.assertEqual(full_digest, hashlib.sha256(payload).hexdigest())
            self.assertNotEqual(full_digest, empty_digest)
            self.assertEqual(len(sources._SHA256_CACHE), 1)

    def test_read_oserror_preserves_size_and_mtime(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "unreadable.csv")
            payload = b"nan,0,1\n500,1,2\n"
            with open(path, "wb") as handle:
                handle.write(payload)
            st = os.stat(path)

            orig_open = builtins.open

            def failing_open(file, *args, **kwargs):
                if os.path.abspath(file) == os.path.abspath(path):
                    raise PermissionError("simulated read failure")
                return orig_open(file, *args, **kwargs)

            builtins.open = failing_open
            try:
                rec = sources.source_file_record(path)
                self.assertEqual(rec["path"], os.path.abspath(path))
                self.assertEqual(rec["size"], int(st.st_size))
                self.assertEqual(rec["mtime"], float(st.st_mtime))
                self.assertIsNone(rec["sha256"])
                self.assertEqual(len(sources._SHA256_CACHE), 0)
            finally:
                builtins.open = orig_open


class PipelineReplayCompatibilityTests(unittest.TestCase):
    def test_background_subtraction_recipe_replay(self):
        with open(BGSUB_RECIPE, "r", encoding="utf-8") as handle:
            recipe = json.load(handle)

        src_ds = core_data.Dataset(SYNTHETIC_CSV)
        wl_idx = int(np.argmin(np.abs(src_ds.wavelengths - 550.0)))
        neg_mask = src_ds.times < 0
        raw_neg_mean_mod = float(np.mean(src_ds.data[wl_idx, neg_mask])) * 1000.0
        self.assertAlmostEqual(raw_neg_mean_mod, 0.130, places=6)

        node_map = {"s1": src_ds}
        created, report = apply_pipeline_steps(node_map, recipe["pipeline"])
        self.assertEqual(len(created), 1)
        self.assertEqual(report[0]["op"], "background_subtract")

        out_ds = created[0]
        out_neg_mean_mod = float(np.mean(out_ds.data[wl_idx, neg_mask])) * 1000.0
        self.assertAlmostEqual(out_neg_mean_mod, 0.000, places=6)


if __name__ == "__main__":
    unittest.main()

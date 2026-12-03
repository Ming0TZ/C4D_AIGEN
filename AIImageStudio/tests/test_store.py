import os
import struct
import tempfile
import time
import unittest

from imgstudio import store
from tests import fake_codex


def png_bytes(w, h):
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", w, h) + b"\x08\x02\x00\x00\x00"


def jpeg_bytes(w, h, app_payload=b"JFIF\x00" + b"\x00" * 9):
    app0 = b"\xff\xe0" + struct.pack(">H", len(app_payload) + 2) + app_payload
    dqt = b"\xff\xdb" + struct.pack(">H", 4) + b"\x00\x00"
    sof = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, h, w, 1) + b"\x01\x11\x00"
    return b"\xff\xd8" + app0 + dqt + sof + b"\xff\xd9"


def bmp_bytes(w, h):
    info = struct.pack("<IiiHHIIiiII", 40, w, h, 1, 24, 0, 0, 0, 0, 0, 0)
    return b"BM" + struct.pack("<IHHI", 14 + 40, 0, 0, 54) + info


class ImageSizeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, data):
        path = os.path.join(self.tmp.name, name)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def test_png(self):
        self.assertEqual(store.image_size(self.write("a.png", png_bytes(1376, 768))), (1376, 768))

    def test_jpeg_with_large_leading_segment(self):
        path = self.write("a.jpg", jpeg_bytes(1376, 768, app_payload=b"Exif\x00\x00" + b"\x00" * 60000))
        self.assertEqual(store.image_size(path), (1376, 768))

    def test_bmp_top_down_height_is_positive(self):
        self.assertEqual(store.image_size(self.write("a.bmp", bmp_bytes(640, -480))), (640, 480))

    def test_broken_or_unknown_files(self):
        self.assertIsNone(store.image_size(self.write("a.jpg", b"\xff\xd8\xff")))
        self.assertIsNone(store.image_size(self.write("a.txt", b"hello")))
        self.assertIsNone(store.image_size(os.path.join(self.tmp.name, "missing.png")))

    def test_whole_image_files_are_complete(self):
        self.assertTrue(store.image_complete(self.write("a.png", fake_codex.tiny_png())))
        self.assertTrue(store.image_complete(self.write("a.jpg", jpeg_bytes(64, 36))))
        body = b"VP8 " + struct.pack("<I", 4) + b"\x00\x01\x02\x03"
        self.assertTrue(store.image_complete(self.write("a.webp", b"RIFF" + struct.pack("<I", 4 + len(body)) + b"WEBP"
                                                        + body)))

    def test_an_image_file_cut_off_while_it_was_written_is_not_complete(self):
        png = fake_codex.tiny_png()
        self.assertFalse(store.image_complete(self.write("half.png", png[:len(png) // 2])))
        self.assertFalse(store.image_complete(self.write("almost.png", png[:-1])))
        self.assertFalse(store.image_complete(self.write("cut.jpg", jpeg_bytes(64, 36)[:-2])))
        body = b"VP8 " + struct.pack("<I", 4) + b"\x00\x01"
        self.assertFalse(store.image_complete(self.write("cut.webp", b"RIFF" + struct.pack("<I", 16) + b"WEBP" + body)))
        self.assertFalse(store.image_complete(self.write("empty.png", b"")))
        self.assertFalse(store.image_complete(os.path.join(self.tmp.name, "missing.png")))


class FitWithinTest(unittest.TestCase):
    def test_sizes_within_the_limit_are_kept(self):
        self.assertEqual(store.fit_within(1280, 720, 4096), (1280, 720))
        self.assertEqual(store.fit_within(4096, 2160, 4096), (4096, 2160))

    def test_larger_sizes_shrink_proportionally(self):
        self.assertEqual(store.fit_within(7680, 4320, 4096), (4096, 2304))
        self.assertEqual(store.fit_within(2000, 9000, 4096), (910, 4096))
        self.assertEqual(store.fit_within(9000, 1, 4096), (4096, 1))


class UniquePathTest(unittest.TestCase):
    def test_adds_numeric_suffix(self):
        with tempfile.TemporaryDirectory() as folder:
            first = store.unique_path(folder, "ag_1", ".jpg")
            self.assertEqual(os.path.basename(first), "ag_1.jpg")
            open(first, "wb").close()
            second = store.unique_path(folder, "ag_1", ".jpg")
            self.assertEqual(os.path.basename(second), "ag_1_2.jpg")
            open(second, "wb").close()
            self.assertEqual(os.path.basename(store.unique_path(folder, "ag_1", ".jpg")), "ag_1_3.jpg")


class ResultMetaTest(unittest.TestCase):
    def test_round_trip_next_to_the_image(self):
        with tempfile.TemporaryDirectory() as folder:
            image = os.path.join(folder, "ag_20261130_101010.jpg")
            open(image, "wb").close()
            store.write_meta(image, {"prompt": "奔驰内饰，超写实渲染", "aspect": "16:9"})
            self.assertTrue(os.path.isfile(os.path.join(folder, "ag_20261130_101010.json")))
            self.assertEqual(store.read_meta(image), {"prompt": "奔驰内饰，超写实渲染", "aspect": "16:9"})

    def test_missing_or_broken_meta_reads_as_empty(self):
        with tempfile.TemporaryDirectory() as folder:
            image = os.path.join(folder, "a.png")
            self.assertEqual(store.read_meta(image), {})
            with open(os.path.join(folder, "a.json"), "w", encoding="utf-8") as f:
                f.write("[not a dict")
            self.assertEqual(store.read_meta(image), {})


class BackupsToDeleteTest(unittest.TestCase):
    def test_keeps_the_newest(self):
        with tempfile.TemporaryDirectory() as folder:
            paths = []
            for i in range(5):
                path = os.path.join(folder, "scene_20261130_10100%d.c4d" % i)
                open(path, "wb").close()
                stamp = time.time() - 100 + i
                os.utime(path, (stamp, stamp))
                paths.append(path)
            self.assertEqual(sorted(store.backups_to_delete(reversed(paths), 3)), paths[:2])
            self.assertEqual(store.backups_to_delete(paths, 5), [])
            self.assertEqual(sorted(store.backups_to_delete(paths, 0)), paths)

    def test_scene_files_the_plugin_did_not_save_are_never_deleted(self):
        with tempfile.TemporaryDirectory() as folder:
            paths = []
            for i, name in enumerate(["我的工程_v01.c4d", "我的工程_20261130.c4d", "scene_20261130_101010.c4d",
                                      "scene_20261130_101010_2.c4d"]):
                paths.append(os.path.join(folder, name))
                open(paths[-1], "wb").close()
                stamp = time.time() - 1000 + i
                os.utime(paths[-1], (stamp, stamp))
            self.assertEqual(store.backups_to_delete(paths, 0), paths[:1:-1])


class BackupFolderTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def make(self, name, age, record=None):
        path = os.path.join(self.folder, name)
        open(path, "wb").close()
        if record is not None:
            store.write_meta(path, record)
        stamp = time.time() - age
        os.utime(path, (stamp, stamp))
        return path

    def test_rotation_deletes_old_backups_with_their_records_and_nothing_else(self):
        old = self.make("场景_20261130_100000.c4d", 300, {"document": "场景.c4d", "folder": ""})
        self.make("场景_20261130_110000.c4d", 200, {"document": "场景.c4d", "folder": ""})
        self.make("场景_20261130_120000.c4d", 100)
        self.make("我的工程_v01.c4d", 900)
        self.assertEqual(store.rotate_backups(self.folder, 2), [old])
        self.assertEqual(sorted(os.listdir(self.folder)), sorted([
            "场景_20261130_110000.c4d", "场景_20261130_110000.json", "场景_20261130_120000.c4d", "我的工程_v01.c4d"]))

    def test_latest_backup_is_the_newest_the_plugin_saved(self):
        self.assertIsNone(store.latest_backup(self.folder))
        self.make("场景_20261130_100000.c4d", 300)
        newest = self.make("场景_20261130_110000.c4d", 200)
        self.make("我的工程_v01.c4d", 10)
        self.assertEqual(store.latest_backup(self.folder), newest)
        self.assertIsNone(store.latest_backup(os.path.join(self.folder, "missing")))

    def test_a_backup_knows_the_scene_it_came_from(self):
        scene_dir = os.path.join(self.folder, "工程")
        os.makedirs(scene_dir)
        recorded = self.make("场景_20261130_100000.c4d", 10, {"document": "场景.c4d", "folder": scene_dir})
        moved = self.make("场景_20261130_110000.c4d", 10, {"document": "场景.c4d", "folder": scene_dir + "_gone"})
        legacy = self.make("未标题_1_20261130_175733_2.c4d", 10)
        self.assertEqual(store.backup_origin(recorded), ("场景.c4d", scene_dir))
        self.assertEqual(store.backup_origin(moved), ("场景.c4d", ""))
        self.assertEqual(store.backup_origin(legacy), ("未标题_1", ""))

    def test_a_restored_copy_gets_a_new_name_that_is_free_in_its_folder(self):
        self.assertEqual(store.restored_name("场景.c4d", self.folder), "场景（恢复）.c4d")
        open(os.path.join(self.folder, "场景（恢复）.c4d"), "wb").close()
        self.assertEqual(store.restored_name("场景.c4d", self.folder), "场景（恢复 2）.c4d")
        self.assertEqual(store.restored_name("未标题 1", ""), "未标题 1（恢复）.c4d")
        self.assertEqual(store.restored_name("", ""), "未标题（恢复）.c4d")


class ForeignFilesTest(unittest.TestCase):
    def test_lists_the_files_in_a_folder_the_plugin_did_not_make(self):
        with tempfile.TemporaryDirectory() as root:
            refs, backups = os.path.join(root, "refs"), os.path.join(root, "backups")
            os.makedirs(refs)
            os.makedirs(backups)
            for folder, names in ((refs, ["ref_101010_view.png", "ref_101010_view_2.png", "ref_01.png", "notes.txt"]),
                                  (backups, ["未标题_1_20261130_175733.c4d", "未标题_1_20261130_175733.json",
                                             "我的工程_v01.c4d"])):
                for name in names:
                    open(os.path.join(folder, name), "wb").close()
            self.assertEqual(sorted(store.foreign_files(refs, "refs")), ["notes.txt", "ref_01.png"])
            self.assertEqual(store.foreign_files(backups, "backups"), ["我的工程_v01.c4d"])
            self.assertEqual(store.foreign_files(os.path.join(root, "missing"), "refs"), [])


class RefQueueTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = os.path.join(self.tmp.name, "refs")
        self.queue = store.RefQueue(self.folder)

    def tearDown(self):
        self.tmp.cleanup()

    def add(self, source):
        path = self.queue.new_path("view")
        with open(path, "wb") as f:
            f.write(png_bytes(324, 183))
        return self.queue.add(path, source)

    def test_new_path_is_ascii_png_inside_the_folder(self):
        path = self.queue.new_path("render")
        self.assertEqual(os.path.dirname(path), self.folder)
        self.assertTrue(path.endswith(".png"))
        os.path.basename(path).encode("ascii")

    def test_add_selects_the_new_item_and_reads_its_size(self):
        self.assertEqual(self.add("透视视图"), 0)
        self.assertEqual(self.add("渲染"), 1)
        self.assertEqual(self.queue.selected, 1)
        self.assertEqual(self.queue.items[0].size, (324, 183))
        self.assertEqual(self.queue.label(0), "图1 · 透视视图")
        self.assertEqual(self.queue.label(1), "图2 · 渲染")

    def test_remove_deletes_the_file_and_keeps_a_sensible_selection(self):
        for source in ("a", "b", "c"):
            self.add(source)
        first = self.queue.items[0].path
        self.queue.selected = 2
        self.queue.remove(0)
        self.assertFalse(os.path.exists(first))
        self.assertEqual([i.source for i in self.queue.items], ["b", "c"])
        self.assertEqual(self.queue.selected, 1)
        self.queue.remove(1)
        self.assertEqual(self.queue.selected, 0)
        self.queue.remove(0)
        self.assertEqual(self.queue.selected, -1)

    def test_remove_never_deletes_files_outside_the_folder(self):
        outside = os.path.join(self.tmp.name, "keep.png")
        with open(outside, "wb") as f:
            f.write(png_bytes(10, 10))
        self.queue.add(outside, "外部")
        self.queue.remove(0)
        self.assertTrue(os.path.exists(outside))

    def test_clear_and_purge(self):
        self.add("a")
        self.add("b")
        stray = os.path.join(self.folder, "ref_090000_clip.png")
        open(stray, "wb").close()
        self.queue.clear()
        self.assertEqual(self.queue.items, [])
        self.assertEqual(self.queue.selected, -1)
        self.assertEqual(os.listdir(self.folder), ["ref_090000_clip.png"])
        self.queue.purge_folder(before=time.time() + 60)
        self.assertEqual(os.listdir(self.folder), [])

    def test_purge_leaves_files_the_plugin_did_not_make(self):
        names = ["客户给的参考图.jpg", "ref_01.png", "notes.txt", "ref_080000_view.png"]
        past = time.time() - 3600
        for name in names:
            path = os.path.join(self.folder, name)
            open(path, "wb").close()
            os.utime(path, (past, past))
        self.queue.purge_folder(before=time.time())
        self.assertEqual(sorted(os.listdir(self.folder)), sorted(names[:3]))

    def test_purge_keeps_files_from_this_run_so_another_panel_keeps_its_references(self):
        old = os.path.join(self.folder, "ref_080000_view.png")
        open(old, "wb").close()
        past = time.time() - 3600
        os.utime(old, (past, past))
        self.add("另一个面板这次加的")
        recent = os.path.basename(self.queue.items[0].path)
        self.queue.purge_folder(before=None)
        self.assertEqual(sorted(os.listdir(self.folder)), sorted(["ref_080000_view.png", recent]))
        self.queue.purge_folder(before=time.time() - 60)
        self.assertEqual(os.listdir(self.folder), [recent])
        self.assertEqual(self.queue.items, [])

    def test_checked_items_are_numbered_in_queue_order(self):
        for source in ("a", "b", "c"):
            self.add(source)
        self.assertFalse(self.queue.toggle(1))
        self.assertEqual(self.queue.send_paths(), [self.queue.items[0].path, self.queue.items[2].path])
        self.assertEqual([self.queue.label(i) for i in range(3)], ["图1 · a", "不发送 · b", "图2 · c"])
        self.assertTrue(self.queue.toggle(1))
        self.assertEqual(self.queue.label(2), "图3 · c")

    def test_move_to_front_makes_the_item_图1_and_keeps_it_selected(self):
        for source in ("a", "b", "c"):
            self.add(source)
        self.queue.move_to_front(2)
        self.assertEqual([i.source for i in self.queue.items], ["c", "a", "b"])
        self.assertEqual(self.queue.selected, 0)
        self.assertEqual(self.queue.label(0), "图1 · c")

    def test_drop_missing_removes_items_whose_file_is_gone(self):
        for source in ("a", "b", "c"):
            self.add(source)
        self.queue.selected = 2
        missing = self.queue.items[1].path
        os.remove(missing)
        self.assertEqual(self.queue.drop_missing(), [missing])
        self.assertEqual([i.source for i in self.queue.items], ["a", "c"])
        self.assertEqual(self.queue.selected, 1)
        self.assertEqual(self.queue.drop_missing(), [])

    def test_paths(self):
        self.add("a")
        self.add("b")
        self.assertEqual(self.queue.paths(), [i.path for i in self.queue.items])

    def test_while_held_removed_references_keep_their_files_until_released(self):
        for source in ("a", "b", "c"):
            self.add(source)
        paths = self.queue.paths()
        self.queue.hold()
        self.queue.remove(0)
        self.queue.clear()
        self.assertEqual(self.queue.items, [])
        self.assertTrue(all(os.path.exists(p) for p in paths))
        self.queue.release()
        self.assertFalse(any(os.path.exists(p) for p in paths))
        self.add("d")
        self.queue.remove(0)
        self.assertEqual(os.listdir(self.folder), [])


class ProcessStartTimeTest(unittest.TestCase):
    def test_is_in_the_recent_past(self):
        started = store.process_start_time()
        self.assertLess(started, time.time())
        self.assertGreater(started, time.time() - 24 * 3600)


BITBUCKET = "Software\\Microsoft\\Windows\\CurrentVersion\\Explorer\\BitBucket\\Volume\\"
EXPLORER_POLICY = "Software\\Microsoft\\Windows\\CurrentVersion\\Policies\\Explorer"
VOLUME_C, VOLUME_D = "{11111111-1111-1111-1111-111111111111}", "{22222222-2222-2222-2222-222222222222}"


class DeletingTest(unittest.TestCase):
    def test_only_local_drives_have_a_recycle_bin(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "a.png")
            self.assertTrue(store.recycle_bin_available(path, switched_off=lambda drive: False))
            self.assertTrue(store.recycle_bin_available("\\\\?\\" + path, switched_off=lambda drive: False))
        self.assertFalse(store.recycle_bin_available(r"\\localhost\C$\Users\a.png"))
        self.assertFalse(store.recycle_bin_available(r"\\?\UNC\localhost\C$\Users\a.png"))

    def test_a_local_drive_whose_bin_is_switched_off_has_none(self):
        with tempfile.TemporaryDirectory() as folder:
            asked = []
            self.assertFalse(store.recycle_bin_available(os.path.join(folder, "a.png"),
                                                         switched_off=lambda drive: asked.append(drive) or True))
            self.assertEqual(asked, [os.path.splitdrive(os.path.abspath(folder))[0]])

    def switched_off(self, registry, volume=VOLUME_C):
        """What Windows would do on drive C: with these registry numbers, {(key, value name): number}."""
        return store.bin_switched_off("C:", number=lambda root, key, name: registry.get((key, name)),
                                      volume_id=lambda drive: volume)

    def test_the_bin_is_on_unless_windows_is_told_otherwise(self):
        self.assertFalse(self.switched_off({}))
        self.assertFalse(self.switched_off({(BITBUCKET + VOLUME_C, "NukeOnDelete"): 0}))
        self.assertFalse(self.switched_off({(BITBUCKET + VOLUME_D, "NukeOnDelete"): 1}))

    def test_the_bin_can_be_switched_off_for_one_drive_or_by_policy_for_all(self):
        self.assertTrue(self.switched_off({(BITBUCKET + VOLUME_C, "NukeOnDelete"): 1}))
        self.assertTrue(self.switched_off({(EXPLORER_POLICY, "NoRecycleFiles"): 1}))

    def test_a_drive_windows_cannot_name_counts_as_having_its_bin_on(self):
        # Then Windows itself still asks before it deletes anything for good.
        self.assertFalse(self.switched_off({(BITBUCKET + VOLUME_C, "NukeOnDelete"): 1}, volume=None))

    def test_delete_files_removes_them_for_good(self):
        with tempfile.TemporaryDirectory() as folder:
            paths = [os.path.join(folder, name) for name in ("a.png", "a.json")]
            for path in paths:
                open(path, "wb").close()
            store.delete_files(paths + [os.path.join(folder, "gone.png")])
            self.assertEqual(os.listdir(folder), [])


class GalleryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = os.path.join(self.tmp.name, "gallery")
        self.gallery = store.Gallery(self.folder)

    def tearDown(self):
        self.tmp.cleanup()

    def make(self, name, age):
        path = os.path.join(self.folder, name)
        with open(path, "wb") as f:
            f.write(png_bytes(10, 10))
        stamp = time.time() - age
        os.utime(path, (stamp, stamp))
        return path

    def test_refresh_sorts_by_time_and_shows_the_newest(self):
        old = self.make("b.png", 100)
        new = self.make("a.jpg", 10)
        self.make("notes.txt", 5)
        self.gallery.refresh()
        self.assertEqual(self.gallery.paths, [old, new])
        self.assertEqual(self.gallery.current(), new)
        self.assertEqual(self.gallery.position(), (2, 2))

    def test_step_stops_at_both_ends(self):
        first = self.make("1.png", 30)
        self.make("2.png", 20)
        last = self.make("3.png", 10)
        self.gallery.refresh()
        self.gallery.step(1)
        self.assertEqual(self.gallery.current(), last)
        self.gallery.step(-5)
        self.assertEqual(self.gallery.current(), first)
        self.assertEqual(self.gallery.position(), (1, 3))

    def trash(self, paths):
        self.trashed.append(list(paths))
        for path in paths:
            os.remove(path)

    def test_remove_trashes_the_image_with_its_record_and_shows_the_next_one(self):
        self.trashed = []
        first = self.make("1.png", 30)
        middle = self.make("2.png", 20)
        last = self.make("3.png", 10)
        store.write_meta(middle, {"prompt": "镀铬金属球"})
        self.gallery.refresh()
        self.gallery.step(-1)
        self.gallery.remove(middle, self.trash)
        self.assertEqual(self.trashed, [[middle, os.path.join(self.folder, "2.json")]])
        self.assertEqual(self.gallery.paths, [first, last])
        self.assertEqual(self.gallery.current(), last)
        self.gallery.remove(last, self.trash)
        self.assertEqual(self.gallery.current(), first)

    def test_clear_trashes_every_image_and_record(self):
        self.trashed = []
        first = self.make("1.png", 30)
        second = self.make("2.jpg", 20)
        store.write_meta(second, {"prompt": "木桌"})
        self.make("notes.txt", 5)
        self.gallery.refresh()
        self.gallery.clear(self.trash)
        self.assertEqual(sorted(self.trashed[0]), sorted([first, second, os.path.join(self.folder, "2.json")]))
        self.assertEqual((self.gallery.paths, self.gallery.current(), self.gallery.position()), ([], None, (0, 0)))
        self.assertEqual(os.listdir(self.folder), ["notes.txt"])

    def test_a_failed_trash_leaves_the_gallery_as_it_was(self):
        def refuse(paths):
            raise OSError("回收站不可用")

        images = [self.make("1.png", 20), self.make("2.png", 10)]
        self.gallery.refresh()
        with self.assertRaises(OSError):
            self.gallery.clear(refuse)
        with self.assertRaises(OSError):
            self.gallery.remove(images[1], refuse)
        self.assertEqual(self.gallery.paths, images)
        self.assertEqual(self.gallery.current(), images[1])

    def test_a_trash_that_fails_half_way_leaves_the_gallery_showing_what_is_left(self):
        def half(paths):
            os.remove(paths[0])
            raise OSError("没能移到回收站")

        images = [self.make("1.png", 30), self.make("2.png", 20), self.make("3.png", 10)]
        self.gallery.refresh()
        with self.assertRaises(OSError):
            self.gallery.clear(half)
        self.assertEqual(self.gallery.paths, images[1:])
        self.assertEqual(self.gallery.current(), images[2])

    def test_refresh_keeps_the_current_image(self):
        first = self.make("1.png", 30)
        self.make("2.png", 20)
        self.gallery.refresh()
        self.gallery.step(-1)
        self.make("3.png", 10)
        self.gallery.refresh()
        self.assertEqual(self.gallery.current(), first)

    def test_add_jumps_to_the_new_image(self):
        self.make("1.png", 30)
        self.gallery.refresh()
        path = self.gallery.new_path("ag_20261130_101010", ".jpg")
        self.assertEqual(os.path.dirname(path), self.folder)
        with open(path, "wb") as f:
            f.write(b"x")
        self.gallery.add(path)
        self.assertEqual(self.gallery.current(), path)
        self.assertEqual(self.gallery.position(), (2, 2))

    def test_empty_gallery(self):
        self.gallery.refresh()
        self.assertIsNone(self.gallery.current())
        self.assertEqual(self.gallery.position(), (0, 0))
        self.gallery.step(1)
        self.assertIsNone(self.gallery.current())



@unittest.skipUnless(os.environ.get("AISTUDIO_RECYCLE_TESTS") == "1",
                     "puts a small file into the real Recycle Bin; set AISTUDIO_RECYCLE_TESTS=1 to run")
class RecycleBinTest(unittest.TestCase):
    def test_moves_files_with_chinese_names_to_the_recycle_bin(self):
        with tempfile.TemporaryDirectory() as folder:
            paths = []
            for name in ("AI生图工作台_回收站测试_1.txt", "AI生图工作台_回收站测试_2.txt"):
                paths.append(os.path.join(folder, name))
                with open(paths[-1], "w", encoding="utf-8") as f:
                    f.write("可以删除")
            store.move_to_recycle_bin(paths)
            self.assertEqual(os.listdir(folder), [])


if __name__ == "__main__":
    unittest.main()

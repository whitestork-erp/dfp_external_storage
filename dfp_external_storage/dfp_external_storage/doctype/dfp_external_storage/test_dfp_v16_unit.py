# Copyright (c) 2026, DFP and Contributors
# See license.txt
"""Site-less unit tests for the Frappe v16 File lifecycle integration.

Run without a site:
	python -m unittest dfp_external_storage.dfp_external_storage.doctype.dfp_external_storage.test_dfp_v16_unit
"""

import unittest
from unittest.mock import MagicMock, call, patch

from frappe.core.doctype.file.file import File

from dfp_external_storage.dfp_external_storage.doctype.dfp_external_storage import (
	dfp_external_storage as dfp,
)


def _bare_file(**fields):
	"""Build a DFPExternalStorageFile without touching the database."""
	doc = dfp.DFPExternalStorageFile.__new__(dfp.DFPExternalStorageFile)
	doc.__dict__.update(
		{
			"doctype": "File",
			"name": "abc123",
			"file_name": "a.pdf",
			"file_url": "",
			"dfp_external_storage": "",
			"dfp_external_storage_s3_key": "",
			"content": b"",
			"is_folder": 0,
		}
	)
	doc.__dict__.update(fields)
	return doc


class TestBeforeValidate(unittest.TestCase):
	def test_runs_frappe_attachment_change_checks_before_s3_detection(self):
		order = []
		doc = _bare_file()
		with (
			patch.object(File, "before_validate", autospec=True, side_effect=lambda self: order.append("frappe")),
			patch.object(
				dfp.DFPExternalStorageFile,
				"dfp_file_url_is_s3_location_check_if_s3_data_is_not_defined",
				autospec=True,
				side_effect=lambda self: order.append("dfp"),
			),
		):
			doc.before_validate()
		self.assertEqual(order, ["frappe", "dfp"])

	def test_permission_error_from_frappe_check_propagates(self):
		doc = _bare_file()
		with patch.object(File, "before_validate", autospec=True, side_effect=PermissionError("denied")):
			with self.assertRaises(PermissionError):
				doc.before_validate()


class TestGetContent(unittest.TestCase):
	def test_local_file_forwards_encodings_to_frappe(self):
		doc = _bare_file(file_url="/files/a.txt")
		with (
			patch.object(File, "get_content", autospec=True, return_value="text") as parent,
			patch.object(dfp.DFPExternalStorageFile, "dfp_is_s3_remote_file", return_value=False),
		):
			self.assertEqual(doc.get_content(encodings=["latin-1"]), "text")
		parent.assert_called_once_with(doc, encodings=["latin-1"])

	def test_s3_file_without_read_permission_raises_not_found(self):
		import frappe

		doc = _bare_file(dfp_external_storage="S3", dfp_external_storage_s3_key="site/a.pdf")
		with (
			patch.object(dfp.DFPExternalStorageFile, "dfp_is_s3_remote_file", return_value=True),
			patch.object(dfp.DFPExternalStorageFile, "is_downloadable", return_value=False),
		):
			with self.assertRaises(frappe.PageDoesNotExistError):
				doc.get_content()


class TestDeleteFileDataContentHook(unittest.TestCase):
	def test_s3_file_deletes_remote_object_and_only_local_thumbnail(self):
		doc = MagicMock()
		doc.dfp_is_s3_remote_file.return_value = True
		dfp.hook_delete_file_data_content(doc, only_thumbnail=False)
		doc.dfp_external_storage_delete_file.assert_called_once_with()
		doc.delete_file_from_filesystem.assert_called_once_with(only_thumbnail=True)

	def test_local_file_falls_back_to_filesystem_delete(self):
		doc = MagicMock()
		doc.dfp_is_s3_remote_file.return_value = False
		dfp.hook_delete_file_data_content(doc, only_thumbnail=True)
		doc.dfp_external_storage_delete_file.assert_not_called()
		doc.delete_file_from_filesystem.assert_called_once_with(only_thumbnail=True)


class TestCacheUsesV16Object(unittest.TestCase):
	def test_before_save_invalidates_public_cache_without_calling_frappe_cache(self):
		import frappe

		doc = MagicMock()
		doc.get_doc_before_save.return_value = None
		doc.dfp_external_storage = "S3"
		doc.dfp_external_storage_s3_key = "site/a.pdf"
		doc.name = "abc123"
		doc._remote_file_local_path_get.return_value = "/file/abc123/a.pdf"
		cache = MagicMock(spec=["delete_value"])  # not callable: frappe.cache() would fail
		with patch.object(frappe, "cache", cache):
			dfp.hook_file_before_save(doc, "before_save")
		cache.delete_value.assert_called_once_with(f"{dfp.DFP_EXTERNAL_STORAGE_PUBLIC_CACHE_PREFIX}abc123")
		self.assertEqual(doc.file_url, "/file/abc123/a.pdf")


class TestHookTargetsExist(unittest.TestCase):
	def test_every_dotted_hook_path_resolves(self):
		import importlib

		from dfp_external_storage import hooks

		paths = [
			*hooks.override_doctype_class.values(),
			*hooks.page_renderer,
			hooks.delete_file_data_content,
			*(p for events in hooks.doc_events.values() for p in events.values()),
		]
		for path in paths:
			module, attr = path.rsplit(".", 1)
			self.assertTrue(hasattr(importlib.import_module(module), attr), path)

	def test_overridden_file_methods_keep_frappe_signatures(self):
		import inspect

		for name in ("get_content", "validate_file_on_disk", "exists_on_disk", "before_validate", "optimize_file"):
			ours = inspect.signature(getattr(dfp.DFPExternalStorageFile, name))
			theirs = inspect.signature(getattr(File, name))
			self.assertEqual(list(ours.parameters), list(theirs.parameters), name)


if __name__ == "__main__":
	unittest.main()

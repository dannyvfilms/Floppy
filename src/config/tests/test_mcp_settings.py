from django.test import SimpleTestCase


class MCPPackageImportTests(SimpleTestCase):
    def test_floppy_mcp_exposes_an_initialized_server(self):
        from floppy_mcp import mcp

        self.assertEqual(mcp.name, "floppy")
        self.assertTrue(mcp.instructions)
        self.assertTrue(mcp.version)

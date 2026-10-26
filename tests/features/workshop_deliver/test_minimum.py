import importlib
import unittest

class Minimum(unittest.TestCase):
    def test_real_delivery_module_exists(self):
        module = importlib.import_module('engineering.parallel_control.ui26_workshop_deliver')
        self.assertTrue(callable(module.DeliveryService.call))

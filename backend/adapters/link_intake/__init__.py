"""Universal link intake foundation; no provider leaves or tool registration."""
from .locators import EphemeralLocators
from .contracts import Candidate, LinkResolution, Receipt
from .service import LinkIntakeService, ProviderRegistry, DeliveryBinding
from .retention import HostBinding, Retention, AuthorizationError
__all__ = ['EphemeralLocators','Candidate','LinkResolution','Receipt','LinkIntakeService','ProviderRegistry',
           'DeliveryBinding','HostBinding','Retention','AuthorizationError']

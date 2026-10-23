class TenancyError(Exception):
    """Erreur métier, traduite en réponse HTTP par l'API."""


class SlugTakenError(TenancyError):
    pass


class EmailTakenError(TenancyError):
    pass


class RoleNotFoundError(TenancyError):
    pass


class InvitationInvalidError(TenancyError):
    pass


class LastOwnerError(TenancyError):
    pass


class RoleEscalationError(TenancyError):
    """Attribuer un rôle plus puissant que le sien est interdit."""


class ServiceAccountNotFoundError(TenancyError):
    pass


class NameTakenError(TenancyError):
    pass

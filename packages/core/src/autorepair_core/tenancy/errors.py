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


class SelfSuspensionError(TenancyError):
    """Un administrateur ne se suspend pas depuis l'équipe : il passe par son propre compte."""


class RoleEscalationError(TenancyError):
    """Attribuer un rôle plus puissant que le sien est interdit."""


class ServiceAccountNotFoundError(TenancyError):
    pass


class NameTakenError(TenancyError):
    pass


class BuiltinRoleError(TenancyError):
    """Les rôles intégrés ne se modifient ni ne se suppriment."""


class RoleInUseError(TenancyError):
    """Rôle encore attribué à un membre ou à une invitation en attente."""


class RoleKeyTakenError(TenancyError):
    pass

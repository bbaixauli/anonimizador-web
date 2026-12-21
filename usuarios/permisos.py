from .models import Usuario
from .roles import PERMISOS


class PermisosPorRol:
    """Los permisos de los roles que tenía la cuenta al entrar. Salen del código, no de las tablas de permisos de
    Django."""

    def get_all_permissions(self, user, obj=None):
        if not user.is_active or user.is_anonymous or obj is not None:
            return set()
        if not hasattr(user, "_permisos_por_rol"):
            nombres = user.groups.values_list("name", flat=True)
            user._permisos_por_rol = {str(p) for n in nombres if n in PERMISOS for p in PERMISOS[n]}
        return user._permisos_por_rol

    def has_perm(self, user, perm, obj=None):
        return perm in self.get_all_permissions(user, obj)

    def get_user(self, user_id):
        return Usuario.objects.filter(pk=user_id, is_active=True).first()

from django import forms, template

register = template.Library()


@register.filter
def es_casilla(campo) -> bool:
    return isinstance(campo.field.widget, forms.CheckboxInput)

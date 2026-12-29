"""Цвета интерфейса JARVIS. Первое значение для тёмной темы, второе для светлой."""

from string import Template

from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import QLabel, QPushButton


COLORS = {
    "canvas": ("#0d0d0d", "#ffffff"),
    "sidebar": ("#191918", "#f6f6f4"),
    "surface": ("#20201f", "#fafaf9"),
    "menu": ("#2b2b2b", "#ffffff"),
    "code": ("#1c1c1b", "#f1f3f5"),
    "line": ("#2e2e2d", "#e4e4e1"),
    "border": ("#3c3c39", "#d4d5d3"),
    "hover": ("#2e2e2c", "#eaeae7"),
    "selected": ("#393938", "#e1e2df"),
    "scroll": ("#515151", "#c5c6c3"),
    "heading": ("#f1f0eb", "#171817"),
    "text": ("#d7d6cf", "#262725"),
    "secondary": ("#bdbcb6", "#4f514e"),
    "muted": ("#a4a39c", "#676965"),
    "disabled": ("#888781", "#828480"),
    "icon": ("#ececec", "#383a37"),
    "accent": ("#79baff", "#135da8"),
    "tint": ("#142031", "#e8f2ff"),
    "tint_hover": ("#1b314b", "#d8eaff"),
    "bubble": ("#15202e", "#ebf3ff"),
    "question": ("#69afff", "#144f8e"),
    "primary": ("#306aac", "#2267b0"),
    "primary_hover": ("#377ac4", "#1a5593"),
    "highlight": ("#37608e", "#bedbfa"),
    "focus": ("#4774a4", "#5087c0"),
    "ready": ("#509fff", "#2875c7"),
    "busy": ("#e2ad62", "#ac641c"),
    "success": ("#70dcb0", "#137552"),
    "danger": ("#ff8787", "#b4252e"),
    "document": ("#e7a65a", "#a06013"),
    "search": ("#71b5fa", "#176dbe"),
    "program": ("#a68cff", "#7046c8"),
    "idea": ("#71cba0", "#187855"),
}


class Theme:
    def __init__(self, render_icon, light=False):
        self.render_icon = render_icon
        self.set_light(light)

    def set_light(self, light):
        self.light = light
        self.colors = {name: pair[int(light)] for name, pair in COLORS.items()}

    def style(self, template):
        return Template(template).substitute(self.colors)

    def icon(self, name, role="icon"):
        return self.render_icon(name, self.colors[role])

    def bind(self, target, name, role="icon", size=0):
        # Запоминаем текущий значок, включая состояния «стоп» и «скопировано».
        target.theme_icon = (name, role, size)
        icon = self.icon(name, role)
        if size:
            target.setPixmap(icon.pixmap(size, size))
        else:
            target.setIcon(icon)

    def refresh_icons(self, root):
        for target in root.findChildren((QPushButton, QAction, QLabel)):
            spec = getattr(target, "theme_icon", None)
            if spec:
                self.bind(target, *spec)

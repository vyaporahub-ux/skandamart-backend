from django.shortcuts import render

from ..access import staff_only


@staff_only
def chats(request):
    """The inbox. The conversations themselves come through the socket, see support/consumers.py."""
    return render(request, 'panel/chats.html', {'title': 'Chats'})

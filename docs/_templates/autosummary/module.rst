{{ fullname | escape | underline }}

.. automodule:: {{ fullname }}
   :members:
   :member-order: bysource
{%- if fullname == "pred_brain.exp.hue" %}

The room-light locations used by the bundled mapping are:

.. image:: ../../../assets/lights.jpg
   :alt: Plan of the Hue light locations in the RUB GAFO Exploration Room
   :width: 100%
{% endif %}

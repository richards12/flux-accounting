.. _fair-share:

######################
Fair-Share Calculation
######################

*key terms: weighted walk*

This document outlines how fair-share is calculated for a hierarchy of banks
and user-bank associations in a flux-accounting database.

An *association* is the pairing of a user with a bank. A user who belongs to
multiple banks has a separate association, with separate shares, usage, and
fair-share value, for each bank.

********
Overview
********

Fair-share is a metric used to ensure equitable resource allocation among
associations within a shared system. It represents the ratio between the amount
of resources an association is allocated versus the amount actually consumed.

The fair-share value influences an association's priority when submitting jobs
to the system, adjusting dynamically to reflect current usage compared to
allocated shares. High consumption relative to allocation can decrease an
association's fair-share value, reducing their priority for future resource
allocation, thereby promoting balanced usage across all associations to
maintain system fairness and efficiency.

Fair-share values range between 0 and 1, with values closer to 1 indicating
low prior usage relative to allocated resources. Associations are granted an
initial fair-share value of 0.5 when they are first added to the
flux-accounting database.

flux-accounting dynamically adjusts fair-share as resources are consumed.
Historical job usage diminishes in significance over time, ensuring that
short-term heavy usage does not permanently impact an association's fair-share.

***********************
Weighted Tree Structure
***********************

The hierarchy of banks and users in the flux-accounting database can be
described in a hierarchical weighted tree structure. Below is an example
structure:

.. code-block:: text

    root
    ├── A
    │   ├── user1
    │   └── user2
    ├── B
    │   ├── user3
    │   └── user4
    └── C
        ├── user2
        └── user5

Here, ``user2`` appears under both bank ``A`` and bank ``C``. These leaves
represent two distinct associations: (``user2``, ``A``) and (``user2``,
``C``).

This structure is used to model relationships between banks and associations,
where:

- each bank and association has usage and shares
- parent banks aggregate information about their subtree
- banks receive intermediate weights that determine traversal order
- final fair-share values are assigned to association leaves

Each bank in the hierarchy can have a parent (aside from the root bank) and
children, forming a tree. Sub-banks are intermediate nodes, and associations
are the leaf nodes.

The node's attributes help determine its position and contribution within the
tree. These attributes consist of:

- **shares**: the node's share in its parent node
- **usage**: how many resources the node has consumed

The ``weighted_tree_node_t`` class models a node in a weighted hierarchical
tree used to calculate fair-share distribution across a resource hierarchy (in
flux-accounting's case, a hierarchy of banks and associations).

Although both banks and associations receive weights during the calculation,
those weights are not fair-share values. A bank's weight determines when its
subtree is visited. The resulting global order of association leaves determines
the fair-share values stored in the database.

***************
The Calculation
***************

The calculation has two distinct stages. First, children are ordered locally
within each parent. Second, a hierarchical weighted walk turns that local
ordering into a global ordering of all active associations.

Local weights
-------------

For each parent, the weight of each child :math:`n` is calculated relative to
the other children of that same parent:

.. math::

  \text{weight}_{n} = \frac{\text{shares}_{weighted}}{\text{usage}_{weighted}}

The weighted shares and weighted usage values are the proportion of a node's
shares and usage among that node and its siblings:

.. math::

  \text{shares}_{weighted} = \frac{\text{shares}_{n}}{\text{shares}_{n+siblings}}

.. math::

  \text{usage}_{weighted} = \frac{\text{usage}_{n}}{\text{usage}_{n+siblings}}

Children are sorted in descending order by weight. A child with zero shares has
weight zero. A child with nonzero shares and zero usage receives the maximum
weight so that it is visited before children with nonzero usage.

The weights at one level are not multiplied by weights at another level. In
particular, the normalized shares displayed by :doc:`bank-info` are a separate
reporting value and are not used as the node weights in the weighted walk.

Hierarchical weighted walk
--------------------------

Starting at the root, the algorithm recursively visits children, depth first,
in descending weight order. When a child is a bank, the walk descends into that
bank and visits its subtree before proceeding to the next lower-weight sibling
bank.
When a child is an association leaf, the association receives the next position
in the global visit order.

In simplified form, the algorithm is:

.. code-block:: text

   aggregate association usage into every ancestor bank

   visit(parent):
       calculate each child's weight relative to its siblings
       sort the children by descending weight
       for each child in that order:
           if child is a bank:
               visit(child)
           otherwise:
               record the association in the global visit order

Consequently, if one bank has a strictly greater weight than a sibling bank,
every association in the higher-weight bank's subtree is visited before every
association in the lower-weight sibling's subtree. This applies recursively to
arbitrarily deep bank hierarchies.

For example, consider a hierarchy with several organizational levels:

.. code-block:: text

   root
   ├── Dept A
   │   ├── Group A.1
   │   │   ├── Bank A.1.a
   │   │   └── Bank A.1.b
   │   └── Group A.2
   ├── Dept B
   │   ├── Group B.1
   │   └── Group B.2
   └── Dept C
       ├── Group C.1
       └── Group C.2

If Department A has a strictly greater local weight than Departments B and C,
the walk visits all active associations below Department A before any
association below Departments B or C. Within Department A, Groups A.1 and A.2
are independently ordered using their local weights, and the same procedure is
repeated for their child banks and associations. A descendant's local weight
cannot move it ahead of an
association in a higher-ranked sibling department, because the walk completes
the higher-ranked department's subtree first.

Final association fair-share
----------------------------

Let :math:`N` be the total number of active association leaves in the tree and
let :math:`q` be an association's one-based position in the global visit order,
where :math:`q=1` is visited first. Its fair-share value is:

.. math::

  F(q) = \frac{N-q+1}{N}

Thus, the first association receives :math:`1`, the second receives
:math:`(N-1)/N`, and the last receives :math:`1/N`. Banks do not receive final
fair-share values; their aggregate usage and local weights affect the order in
which association leaves are visited.

Ties
----

Associations with equal weights under the same parent receive the same
fair-share value, and the tied group consumes the corresponding number of
positions in the global order. When sibling banks have equal weights, their
children are merged into a virtual node and sorted together. Their descendant
associations may therefore interleave rather than one tied bank's entire
subtree being visited first. Statements about one complete subtree preceding
another require the parent-level weights to be strictly ordered.

an example
----------

Consider the following hierarchy of accounts and users, represented in a table format:

.. list-table::
   :header-rows: 1
   :widths: 10 15 10 10

   * - parent
     - name
     - shares
     - usage
   * - root
     -
     - 1000
     - 133
   * - root
     - account1
     - 1000
     - 121
   * - account1
     - leaf.1.1
     - 10000
     - 100
   * - account1
     - leaf.1.2
     - 1000
     - 11
   * - account1
     - leaf.1.3
     - 100000
     - 10
   * - root
     - account2
     - 100
     - 11
   * - account2
     - leaf.2.1
     - 100000
     - 8
   * - account2
     - leaf.2.2
     - 10000
     - 3
   * - root
     - account3
     - 10
     - 1
   * - account3
     - leaf.3.1
     - 100
     - 0
   * - account3
     - leaf.3.2
     - 10
     - 1

The tree hierarchy is as follows:

.. code-block:: text

   root
   ├── account1
   │   ├── leaf.1.1
   │   ├── leaf.1.2
   │   └── leaf.1.3
   ├── account2
   │   ├── leaf.2.1
   │   └── leaf.2.2
   └── account3
       ├── leaf.3.1
       └── leaf.3.2

Let's walk through the weight calculation for one of the users in this
hierarchy: ``leaf.3.2``:

.. list-table::
   :header-rows: 1
   :widths: 10 15 10 10

   * - parent
     - name
     - shares
     - usage
   * - account3
     - leaf.3.2
     - 10
     - 1

We can calculate ``leaf.3.2``'s weighted shares with the equation we defined
above:

.. math::

  \text{s_weighted}_{leaf.3.2} = \frac{\text{shares}_{leaf.3.2}}{\text{shares}_{leaf.3.2+siblings}} = \frac{\text{10}}{\text{110}} = \text{0.0909091}

.. math::

  \text{u_weighted}_{leaf.3.2} = \frac{\text{usage}_{leaf.3.2}}{\text{usage}_{leaf.3.2+siblings}} = \frac{\text{1}}{\text{1}} = \text{1}

So, the final weight for ``leaf.3.2`` can be calculated as the following:

.. math::

  \text{weight}_{leaf.3.2} = \frac{\text{s_weighted}_{leaf.3.2}}{\text{u_weighted}_{leaf.3.2}} = \frac{\text{0.0909091}}{\text{1}} = \text{0.0909091}

We apply the same process to a bank that holds users. Take ``account3`` for example:

.. list-table::
   :header-rows: 1
   :widths: 10 15 10 10

   * - parent
     - name
     - shares
     - usage
   * - root
     - account3
     - 10
     - 1

.. math::

  \text{s_weighted}_{account3} = \frac{\text{shares}_{account3}}{\text{shares}_{account3+siblings}} = \frac{\text{10}}{\text{1110}} = \text{0.00900901}

.. math::

  \text{u_weighted}_{account3} = \frac{\text{usage}_{account3}}{\text{usage}_{account3+siblings}} = \frac{\text{1}}{\text{133}} = \text{0.0075188}

.. math::

  \text{weight}_{account3} = \frac{\text{s_weighted}_{account3}}{\text{u_weighted}_{account3}} = \frac{\text{0.00900901}}{\text{0.0075188}} = \text{1.1982}

We repeat this process for every user and sub-bank in the hierarchy:

.. list-table::
   :header-rows: 1
   :widths: 10 15 10

   * - parent
     - name
     - weight
   * - root
     -
     -
   * - root
     - account1
     - 0.990246
   * - account1
     - leaf.1.1
     - 0.109009
   * - account1
     - leaf.1.2
     - 0.0990991
   * - account1
     - leaf.1.3
     - 10.9009
   * - root
     - account2
     - 1.08927
   * - account2
     - leaf.2.1
     - 1.25
   * - account2
     - leaf.2.2
     - 0.333333
   * - root
     - account3
     - 1.1982
   * - account3
     - leaf.3.1
     - 1.84467
   * - account3
     - leaf.3.2
     - 0.909091

After sorting the banks in descending order, we see that ``account3`` has the
highest weight at 1.1982, followed by ``account2`` at 1.08927, and then finally
``account1`` at 0.990246. Each bank's set of users are then sorted by their
weight. If we look at ``account3``, we see that ``leaf.3.1`` has the highest
weight at 1.84467. Therefore, ``leaf.3.1`` receives the highest rank of all of
the users. ``leaf.3.2`` follows with the second highest rank, and ``account3``
is now fully sorted. We repeat this process for the rest of the banks in the
hierarchy:

.. list-table::
   :header-rows: 1
   :widths: 10 15 10 10

   * - rank
     - parent
     - name
     - weight
   * -
     -
     - root
     -
   * -
     - root
     - account3
     - 1.1982
   * - **1**
     - account3
     - leaf.3.1
     - 1.84467
   * - **2**
     - account3
     - leaf.3.2
     - 0.909091
   * -
     - root
     - account2
     - 1.08927
   * - **3**
     - account2
     - leaf.2.1
     - 1.25
   * - **4**
     - account2
     - leaf.2.2
     - 0.333333
   * -
     - root
     - account1
     - 0.990246
   * - **5**
     - account1
     - leaf.1.3
     - 10.9009
   * - **6**
     - account1
     - leaf.1.1
     - 0.109009
   * - **7**
     - account1
     - leaf.1.2
     - 0.0990991

There are :math:`N=7` associations in this tree, and ``leaf.2.2`` is
:math:`q=4` in the global visit order. Therefore, its fair-share value is:

.. math::

  \text{F}_{leaf.2.2} = \frac{N-q+1}{N} = \frac{7-4+1}{7} = \text{0.571429}

After performing a *weighted walk* on this hierarchy, the fair-share distribution
for the users look like this:

.. list-table::
   :header-rows: 1
   :widths: 10 15 10 10 10

   * - bank
     - username
     - raw shares
     - raw usage
     - fair-share
   * - root
     -
     - 1000
     - 133.0
     -
   * - account1
     -
     - 1000
     - 121.0
     -
   * - account1
     - leaf.1.1
     - 10000
     - 100.0
     - 0.285714
   * - account1
     - leaf.1.2
     - 1000
     - 11.0
     - 0.142857
   * - account1
     - leaf.1.3
     - 100000
     - 10.0
     - 0.428571
   * - account2
     -
     - 100
     - 11.0
     -
   * - account2
     - leaf.2.1
     - 100000
     - 8.0
     - 0.714286
   * - account2
     - leaf.2.2
     - 10000
     - 3.0
     - 0.571429
   * - account3
     -
     - 10
     - 1.0
     -
   * - account3
     - leaf.3.1
     - 100
     - 0.0
     - 1.0
   * - account3
     - leaf.3.2
     - 10
     - 1.0
     - 0.857143

********
Glossary
********

weighted walk
  A tie-aware, depth-first traversal of the hierarchy. At every parent, children
  are ordered by weights calculated relative to their siblings. The resulting
  global association order determines final fair-share values.

local weight
  A sibling-relative shares-to-usage ratio used to order a parent's children
  during the weighted walk. It is not a final fair-share value.

visit position
  An association's one-based position in the global weighted-walk order, with
  the most favored association at position one.

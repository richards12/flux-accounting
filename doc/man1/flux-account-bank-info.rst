.. flux-help-section: flux account

=========================
flux-account-bank-info(1)
=========================


SYNOPSIS
========

**flux** **account** **bank-info** [OPTIONS]

DESCRIPTION
===========

.. program:: flux account bank-info

:program:`flux account bank-info` displays normalized shares and usage for a
bank hierarchy, along with final fair-share values for user-bank associations.
Banks do not have final fair-share values. By default, if no options are
specified, the command shows information for the current user.

.. option:: -t/--tree <bank>

    Display all children of <bank>, including users.

.. option:: -T/--tree-no-users <bank>

    Display all children of <bank>, excluding users.

.. option:: -r/--to-root <bank>

    Display all parents for <bank> up to the root.

.. option:: -u/--user <user>

    Display all banks for <user>.

.. option:: -v/--verbose

    Display detailed usage information.

.. option:: -P/--parsable

    Output pipe (``|``) delimited columns for easy parsing.

.. option:: -n/--noheader

    Do not display column headers.

.. option:: -x/--exclude <bank>

    Do not display <bank> in output (defaults to 'expired').

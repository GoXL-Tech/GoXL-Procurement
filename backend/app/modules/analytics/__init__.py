"""Dashboard and CEO Summary: a read-only roll-up over the modules that own the numbers.

It owns no table and writes nothing. Figures are read, when a screen is asked for, through
each owning module's public interface; readers are registered at start-up, so a module a
company has not licensed simply contributes no panel. What cannot be read is named in
`not_available` with the reason, never filled in with a zero.
"""

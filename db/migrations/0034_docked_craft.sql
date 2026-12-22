-- What is docked to a station (api/place.py, DOCKED_SQL). SATCAT files a docked craft under the
-- NORAD number of what it is docked to, and the table's key begins with the craft's own number, so
-- a station's page would read every row of every kept read to find its visitors. A few dozen rows
-- of each read are docked: the index holds only those.

CREATE INDEX IF NOT EXISTS raw_satcat_docked ON raw_satcat (orbit_center)
    WHERE orbit_type = 'DOC';

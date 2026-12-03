# 0.16.1: skill history follows the data folder's new name

- **Machine data:** after 0.16.0 renamed `.workflow-manager-data/` to `.delegate-data/`, every skill showed as edited,
  because its saved versions kept board files under the old name. One commit on top of the skill history moves
  them to the new name, contents unchanged: no new version, and nothing you haven't published is saved. Older
  versions keep the old name, and restoring one still works.
- **Your own files:** nothing changes.

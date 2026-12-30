# The library for fingerprint readers

Newer readers of Egis and LighTuning, among them those of many Samsung Galaxy Books, keep a finger only when it comes over the secure
connection (SDCP). The library that comes with the system doesn't know it, so such a reader says that the finger is added and keeps nothing.

`secure-connection.patch` brings it to libfprint 1.94.100, the newest release of the fprint project. `build/finger.sh` fetches that release, applies
the patch, runs the project's own tests and leaves the library in `.work/finger`. It is installed as `/usr/lib/ashref/finger/libfprint-2.so.2`, and only
the fingerprint service uses it (`fprintd.service.d/ashref.conf`). The system's own library stays where it is.

- The secure connection was written by Joshua Grisham. John Vincent Corcega, itAlex240 and others brought it to more readers and repaired it:
  <https://github.com/itAlex240/libfprint-egismoc-sdcp>.
- Added here: the port to 1.94.100, a check of every length a reader reports before it is used. An order to the reader is always finished, also when
  the task is cancelled, and the sensor is put to rest with its own order instead of a reset of the device.
- Three recordings made with the old protocol are left out of the tests, as the answers in them are no longer the ones expected.

The library is free software under the GNU Lesser General Public License 2.1 or later, and so is this patch.

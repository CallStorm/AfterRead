from afterread.adapters.s3 import remove_objects, storage


def cleanup(key):
    with storage() as client:
        remove_objects(client, key, key + ".thumb")

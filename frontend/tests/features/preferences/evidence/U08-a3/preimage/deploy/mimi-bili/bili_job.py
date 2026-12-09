"""U08 source-job entry; U22 calls this from its existing scheduler.

Does not create a parallel scheduler or rate source content. An actual source
scorer submits its numeric score via rated_video; browser votes are separate.
"""
from ui26_preferences import BiliPreferencesConsumer


def run_automatic(preferences, api, *, principal, profile, keyword,
                  threshold, folder_id, authorized):
    consumer = BiliPreferencesConsumer(preferences, api, threshold=threshold,
                                       folder_id=folder_id, authorized=authorized)
    return consumer.browse(principal, profile, keyword)


def rated_video(preferences, api, *, principal, profile, video, score, rating_id,
                threshold, folder_id, authorized):
    consumer = BiliPreferencesConsumer(preferences, api, threshold=threshold,
                                       folder_id=folder_id, authorized=authorized)
    return consumer.rated(principal, profile, video, score, rating_id)

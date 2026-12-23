"""Indian states and union territories, with the codes GST uses."""
import re

STATES = {
    'Andaman and Nicobar Islands': '35', 'Andhra Pradesh': '37', 'Arunachal Pradesh': '12', 'Assam': '18', 'Bihar': '10', 'Chandigarh': '04', 'Chhattisgarh': '22',
    'Dadra and Nagar Haveli and Daman and Diu': '26', 'Delhi': '07', 'Goa': '30', 'Gujarat': '24', 'Haryana': '06', 'Himachal Pradesh': '02', 'Jammu and Kashmir': '01',
    'Jharkhand': '20', 'Karnataka': '29', 'Kerala': '32', 'Ladakh': '38', 'Lakshadweep': '31', 'Madhya Pradesh': '23', 'Maharashtra': '27', 'Manipur': '14', 'Meghalaya': '17',
    'Mizoram': '15', 'Nagaland': '13', 'Odisha': '21', 'Puducherry': '34', 'Punjab': '03', 'Rajasthan': '08', 'Sikkim': '11', 'Tamil Nadu': '33', 'Telangana': '36',
    'Tripura': '16', 'Uttar Pradesh': '09', 'Uttarakhand': '05', 'West Bengal': '19',
}
# These have no legislature, so their half of the tax is called UTGST.
WITHOUT_LEGISLATURE = {'35', '04', '26', '38', '31'}
OTHER_NAMES = {'orissa': 'Odisha', 'pondicherry': 'Puducherry', 'uttaranchal': 'Uttarakhand', 'newdelhi': 'Delhi', 'nctofdelhi': 'Delhi', 'damananddiu': 'Dadra and Nagar Haveli and Daman and Diu', 'dadraandnagarhaveli': 'Dadra and Nagar Haveli and Daman and Diu', 'andamanandnicobar': 'Andaman and Nicobar Islands'}


def _key(text):
    return re.sub(r'[^a-z]', '', str(text).lower().replace('&', 'and'))


KNOWN = {_key(name): name for name in STATES} | OTHER_NAMES


def find_state(text):
    """The official name of a state, however it was typed, or None."""
    return KNOWN.get(_key(text))

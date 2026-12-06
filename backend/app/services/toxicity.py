from app.services.descriptors import calculate_descriptors


def predict_toxicity(smiles: str):
    """
    Simple rule-based toxicity prediction using molecular descriptors.
    """

    descriptors = calculate_descriptors(smiles)

    score = 0

    if descriptors["MolecularWeight"] > 500:
        score += 2

    if descriptors["LogP"] > 5:
        score += 2

    if descriptors["TPSA"] > 140:
        score += 1

    if descriptors["HBD"] > 5:
        score += 1

    if descriptors["HBA"] > 10:
        score += 1

    if descriptors["RotatableBonds"] > 10:
        score += 1

    if score <= 2:
        flag_level = "few_threshold_flags"
    elif score <= 5:
        flag_level = "several_threshold_flags"
    else:
        flag_level = "many_threshold_flags"

    return {
        "Descriptors": descriptors,
        "DescriptorThresholdFlagCount": score,
        "DescriptorThresholdFlagLevel": flag_level,
        "ToxicityScore": score,
        "RiskLevel": "Not assessed",
        "CompatibilityNotes": {
            "ToxicityScore": "Legacy field; this is only the count of crossed descriptor thresholds.",
            "RiskLevel": "Legacy field; toxicity risk is not estimated by this heuristic.",
        },
        "PredictionType": "descriptor_threshold_heuristic",
        "Thresholds": {
            "molecular_weight_g_mol": "> 500",
            "logp": "> 5",
            "tpsa_angstrom2": "> 140",
            "h_bond_donors": "> 5",
            "h_bond_acceptors": "> 10",
            "rotatable_bonds": "> 10",
        },
        "Limitations": [
            "This is a transparent descriptor-threshold heuristic, not a trained or validated toxicity model.",
            "The score is not an experimental toxicology result, safety assessment, or clinical conclusion.",
            "Thresholds are coarse screening rules and do not account for dose, metabolism, exposure, or biological context.",
        ],
    }

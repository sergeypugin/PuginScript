def copy_int_array(int[] source, int[] destination) -> bool {
    if (len(destination) != len(source)) {
        return false;
    }
    int i = 0;
    while (i < len(source)) {
        destination[i] = source[i];
        i += 1;
    }
    return true;
}

def copy_bool_array(bool[] source, bool[] destination) -> bool {
    if (len(destination) != len(source)) {
        return false;
    }
    int i = 0;
    while (i < len(source)) {
        destination[i] = source[i];
        i += 1;
    }
    return true;
}

def clone_int_array(int[] source) -> int[] {
    int[] copy = new int[len(source)];
    copy_int_array(source, copy);
    return copy;
}

def clone_bool_array(bool[] source) -> bool[] {
    bool[] copy = new bool[len(source)];
    copy_bool_array(source, copy);
    return copy;
}
